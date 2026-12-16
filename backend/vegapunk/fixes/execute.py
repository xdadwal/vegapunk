"""The executor: carries out one approved fix with an agent, one fix at a time.

The agent has the read tools and the action tool of its fix's kind: `container_action`,
closed over the fix's own container, or `docker_cleanup` for a fix to Docker itself. Each
action it takes is stored as a step; reads are not. The run happens in a
background task that outlives the request that started it: only `stop` (the administrator)
or `shutdown` cancels it. Like a check, the agent keeps no session: logpose's database is a
temporary directory deleted when the run ends.
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from logpose import (
    Agent,
    AuthError,
    Conversation,
    MaxIterationsError,
    ProviderError,
    RunEnd,
    RunTimeoutError,
    TextDelta,
    ToolCall,
    ToolResult,
    Tracing,
    TurnEnd,
)
from pydantic import BaseModel, Field

from vegapunk.ai import history
from vegapunk.ai import store as ai_store
from vegapunk.ai.gate import SplitGate, all_of, fix_budget_texts, make_split_gate
from vegapunk.ai.operator import RECALL_TOOL, Operator, build_agent, default_make_agent
from vegapunk.ai.prompt import build_fix_prompt, host_line
from vegapunk.ai.prompts_store import DEFAULT_PROMPTS, Prompts, load_prompts
from vegapunk.ai.reasoning import REFUSED_TEXT, refused
from vegapunk.ai.redact import REDACTED, limit_text, redact, scrub_secret
from vegapunk.ai.store import AiConfig
from vegapunk.ai.tools import TOOL_NAMES, build_tools
from vegapunk.config import Settings
from vegapunk.db import connect
from vegapunk.fixes import store, verify
from vegapunk.fixes.decide import AllowAll, Check, Decider, refused_text
from vegapunk.fixes.permissions import AUTO_ACTIONS, AUTO_APPROVED
from vegapunk.fixes.tools import (
    ACTION_TIME_LIMIT,
    ACTION_TOOL_NAMES,
    MAX_OUTPUT,
    ROOT_COMMAND_TIMEOUT,
    ROOT_TOOL,
    build_action_tools,
    host_outcome,
    succeeded,
    tool_names,
)
from vegapunk.fixes.verify import expiry_text
from vegapunk.github.access import RepoAccess
from vegapunk.host.actions import (
    CLIENT_MARGIN,
    DOCKER_STOP_TIMEOUT,
    KEPT_GONE,
    UP_TO_DATE,
    ContainerActions,
    Outcome,
)
from vegapunk.host.docker import DockerError, DockerHost
from vegapunk.host.shell import HostShell, HostTools, check_command
from vegapunk.options import Options, OptionStore, capture_interval, current
from vegapunk.runs.recorder import RunRecorder
from vegapunk.trace.runs import run_database, run_labels
from vegapunk.trace.store import run_tracing
from vegapunk.watch.findings import get_finding

# How long a host command may run before it is killed with its process group.
HOST_COMMAND_TIMEOUT = 60  # seconds
# How long the copy an update kept stays, once the fix is verified (or needs no verifying).
ROLLBACK_KEEP = timedelta(hours=24)

log = logging.getLogger(__name__)

SCRATCH_PREFIX = "vegapunk-check-fix-"  # under the runner's sweep prefix
TOOL_SLACK = 10  # seconds a fix's tool call outlasts the longest Docker wait
STOP_WAIT = 5.0  # seconds `stop` waits for the run to finish its cleanup
REQUEST = DEFAULT_PROMPTS["fix_request"]  # the default; a fix uses its `fix_request` prompt

SKIPPED_EXPIRED = "Skipped: no decision within 24 hours."
STOPPED = "Stopped by the administrator."
KEY_REJECTED = "The AI provider rejected the API key."
TIMEOUT = "The fix took too long."
TOO_MANY_STEPS = "The fix needed too many steps."
PROBLEM = "The fix hit a problem."
NO_REPORT = "The agent ended without a report."
NO_ACTION = "No action was carried out."
NOT_SUPPORTED = "Only fixes to a container, to Docker or to the host can be carried out."
ACTION_SETTLE = 20.0  # at most the host probe's own limit (PROBE_RUN_TIMEOUT 15 s) plus a margin
HOST_RECHECK = timedelta(minutes=1)  # how often an unavailable host shell is probed again
OWN_CONTAINER = "Vegapunk can't stop or restart its own container."
STILL_ACTING = "An action was still in progress and may have completed."
NOTHING_CHANGED = "Nothing was changed: the container already runs the newest image."
NO_COMMAND_WORKED = "No command exited successfully."
LOST_STEP = "A command ran but its record couldn't be saved."
# Said in the report of a fix whose agent used its whole action budget (`fixes.ran_out`).
USED_ALL = "The agent used {all} allowed for this fix, so it may not have finished."

# Asked once a fix's run ends on its own, in the same conversation, for what it achieved: a
# read command exits 0 too, so a command that worked says nothing about the change. Fixed text,
# not an editable prompt: the status depends on it. Asked with no tools (any call is refused).
OUTCOME_REQUEST = (
    "Now say what this fix achieved, in the required shape. outcome: `applied` if the change "
    "the fix describes was made and is in place now; `partly` if only some of it was; "
    "`not_applied` if nothing was changed, or every change was undone or rolled back. Commands "
    "you asked for with `request_root` have not run yet, so they don't count. reason: one "
    "plain sentence saying why. Use only what your tools returned above, and call no tools."
)
NO_TOOLS_NOW = "No tools now: answer with the outcome in the required shape."
OUTCOME_TIME_LIMIT = 120.0  # seconds, at most, and never past the fix's own time limit
OUTCOME_MIN_TIME = 5.0  # seconds left of the fix's time limit below which it isn't asked
OUTCOME_TURNS = 3  # model turns the answer may take (a refused tool call costs one)


class FixOutcome(BaseModel):
    """What the agent says its fix achieved."""

    outcome: Literal["applied", "partly", "not_applied"] = Field(
        description="applied: the change is made and in place; partly: only some of it; "
        "not_applied: nothing changed, or every change was undone or rolled back."
    )
    reason: str = Field(description="One plain sentence saying why.")


COMPOSE_LABEL = "com.docker.compose.project.working_dir"
MAX_FOLDER = 4_096
PROBE_EVERY = timedelta(days=1)  # how often the host's tools are looked at again


def compose_folder(attrs: dict) -> str | None:
    """The Compose project folder a container was started from, read from the label in its
    inspected `Config.Labels`: an absolute path of printable characters, at most 4,096; else
    None. Where commands start; the helper falls back to the home folder if it isn't there."""
    labels = ((attrs or {}).get("Config") or {}).get("Labels") or {}
    folder = labels.get(COMPOSE_LABEL)
    if (
        not isinstance(folder, str)
        or not folder.startswith("/")
        or len(folder) > MAX_FOLDER
        or not folder.isprintable()
    ):
        return None
    return folder


_CONTAINER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")


def folder_for(docker, subject: str | None) -> str | None:
    """The Compose folder of the container named `subject` (a finding's subject), read from
    Docker for that one container; None for the host, a name Docker would not give, a
    container that is gone, or any failure."""
    if not subject or subject == "host" or not _CONTAINER_NAME.fullmatch(subject):
        return None
    try:
        attrs = docker.inspect_container(subject)
        if attrs and str(attrs.get("Name", "")).lstrip("/") == subject:
            return compose_folder(attrs)
    except Exception as exc:
        log.warning("Could not read a container's Compose folder: %s", type(exc).__name__)
    return None


DISCARD_RETRY = timedelta(hours=1)  # after an automatic discard of a kept copy failed


class RequestConflict(Exception):
    """A command request can't be run now (decided already, gone, or host commands can't run
    here): the API answers 409. Any other error is a bug and is not dressed up as one."""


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
        options: OptionStore | None = None,
        shell: HostShell | None = None,
        decider: Decider | None = None,
    ) -> None:
        self._decider: Decider = decider or AllowAll()  # the decision point (fixes/decide.py)
        self._options = options  # the settings file; each fix reads it once, when it starts
        self._settings = settings
        self._docker = docker
        self._actions = actions
        # Runs a host fix's commands; None (as in most tests) and host fixes can't run.
        self._shell = shell
        self._host_reason: str | None = None if shell is not None else "Host fixes can't run here."
        self._host_checked: datetime | None = None
        self._root_only: str | None = None  # why only root requests run (see HostShell)
        self._tools: HostTools | None = None  # what the host has, in memory only
        self._probed_at: datetime | None = None
        self._cwd: str | None = None  # where the running fix's commands start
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
        self._changed = 0  # of those, the ones that changed something (not "up to date")
        self._pre_recorded = False  # the running update recorded its kept copy before renaming
        self._gate: SplitGate | None = None  # the running fix's gate, with its action count
        # Why the running fix's agent stopped short: "actions", "steps" or "time" (None: it
        # ended on its own). Stored as `fixes.ran_out` so the next proposal knows.
        self._ran_out: str | None = None
        # What the running fix's agent said it achieved, and why (None: not asked or no
        # answer). Stored as `fixes.agent_outcome` and `agent_reason`.
        self._outcome: str | None = None
        self._reason: str | None = None
        self._answering = False  # the outcome is being asked for: every tool call is refused
        # Held while an action runs on its worker thread, which nothing can stop: a stopped
        # or timed-out fix's update may still be recreating the container.
        self._action_lock = threading.Lock()
        self._recorder: RunRecorder | None = None  # the record of the running fix's agent run
        self._request: tuple[int, int] | None = None  # the (fix, request) an admin run is at
        # The fix whose requests Run all is running, from the moment it takes the action lock
        # until its thread lets go of it; and whether a Stop (or shutdown) ended that batch.
        self._batch: int | None = None
        self._batch_stop = False
        self._batch_thread: threading.Thread | None = None
        self._discard_failed: dict[int, datetime] = {}  # fix id -> last failed automatic discard

    # ---- database access from async code
    def _with_db(self, fn):
        conn = connect(self._settings.db_path)
        try:
            return fn(conn)
        finally:
            conn.close()

    async def _db(self, fn):
        return await asyncio.to_thread(self._with_db, fn)

    async def run_request(self, fix_id: int, request_id: int, command: str | None) -> dict:
        """Run one command request the administrator approved (optionally edited), through
        the decision point, under the one action lock, and record it as a step. Its time limit
        is fixed: `ROOT_COMMAND_TIMEOUT` as root, `HOST_COMMAND_TIMEOUT` as the user. Settles
        the fix when nothing is left to decide. Raises ExecutorBusy when an action is running,
        and RequestConflict when the request is no longer pending. Returns {"ok", "output"}.
        The work happens on one thread that finishes even if the caller is cancelled, so a
        started command is always recorded."""
        if self._shell is None:
            raise RequestConflict("Host commands can't run here.")
        return await asyncio.to_thread(self._run_request, fix_id, request_id, command)

    def _run_request(self, fix_id: int, request_id: int, command: str | None) -> dict:
        if self.running() or not self._action_lock.acquire(blocking=False):
            raise ExecutorBusy
        try:
            if self.running():  # a fix started between the check and the lock
                raise ExecutorBusy
            # An earlier Stop (of any fix) must not end this command at once. Cleared before
            # `_request` is set: a Stop that can reach this request comes after the clear.
            if self._shell is not None:
                self._shell.clear_stop()
            self._request = (fix_id, request_id)
            conn = connect(self._settings.db_path)
            try:
                return self._run_locked(conn, fix_id, request_id, command)
            finally:
                conn.close()
        finally:
            self._request = None
            self._action_lock.release()

    def batch_running(self, fix_id: int) -> bool:
        """Run all is at work on this fix's requests."""
        return self._batch == fix_id

    async def run_all(self, fix_id: int, edits: dict[int, str]) -> None:
        """Run a waiting fix's pending requests in the order the agent asked them, in the
        background: each as `run_request` runs one (the decision point, a step, the fix
        settled once nothing is left), `edits` (request id -> the command the administrator
        typed) in place of the stored ones. Stops at the first command that isn't ok, and
        leaves the rest pending; a Stop of the fix, or shutdown, ends the command at work and
        starts no other. The action lock is taken here and held by the batch's one thread
        until it ends, so nothing else acts meanwhile. Raises ExecutorBusy when a fix or an
        action is at work, RequestConflict when host commands can't run here."""
        if self._shell is None:
            raise RequestConflict("Host commands can't run here.")
        if self.running() or not self._action_lock.acquire(blocking=False):
            raise ExecutorBusy
        try:
            if self.running():
                raise ExecutorBusy
            self._batch = fix_id
            self._batch_stop = False
            # A thread of its own, not an executor future: nothing can cancel it before it
            # starts and leave the lock held. Stop and shutdown end it through `_batch_stop`
            # and the shell, and the thread always lets go of the lock.
            thread = threading.Thread(
                target=self._run_batch,
                args=(fix_id, dict(edits)),
                name="vegapunk-run-all",
                daemon=True,
            )
            thread.start()
            self._batch_thread = thread
        except BaseException:
            self._batch = None
            self._action_lock.release()
            raise

    def _run_batch(self, fix_id: int, edits: dict[int, str]) -> None:
        """The batch's thread: it owns the action lock `run_all` took."""
        conn = None
        try:
            assert self._shell is not None
            self._shell.clear_stop()  # an earlier Stop must not end this batch at once
            conn = connect(self._settings.db_path)
            while not self._batch_stop:
                pending = [r for r in store.requests(conn, fix_id) if r["state"] == "pending"]
                if not pending:
                    break
                rid = pending[0]["id"]
                self._request = (fix_id, rid)
                if self._batch_stop:  # a Stop that came before `_request` was set
                    break
                try:
                    result = self._run_locked(conn, fix_id, rid, edits.get(rid))
                except RequestConflict:  # the fix closed, or the request was decided meanwhile
                    break
                finally:
                    self._request = None
                if not result["ok"]:
                    break
        except Exception as exc:
            log.error("Run all hit a problem: %s", type(exc).__name__)
        finally:
            if conn is not None:
                conn.close()
            self._request = None
            self._batch = None
            self._batch_stop = False
            self._action_lock.release()

    def _run_locked(self, conn, fix_id: int, request_id: int, command) -> dict:
        assert self._shell is not None
        now = datetime.now(UTC)
        found = next((r for r in store.requests(conn, fix_id) if r["id"] == request_id), None)
        if found is None:
            raise RequestConflict("No such request.")
        used = command if command is not None else found["command"]
        timeout = ROOT_COMMAND_TIMEOUT if found["as_root"] else HOST_COMMAND_TIMEOUT
        claimed = store.start_request(conn, request_id, command=used, timeout=timeout, now=now)
        if claimed is None:
            ahead = store.blocker(conn, request_id)
            if ahead is not None:
                raise RequestConflict(store.out_of_turn(*ahead))
            raise RequestConflict("This request has already been decided.")
        # From here on the request is `running`: whatever fails, the `finally` finishes it
        # and settles the fix, so a database error never leaves it (or its fix) stuck.
        position = None
        try:
            outcome, shown, position = self._run_claimed(conn, fix_id, claimed, used, timeout)
        finally:  # a request is never left `running`, nor its fix left waiting for nothing
            try:
                store.finish_request(conn, request_id, position)
                if store.pending_count(conn, fix_id) == 0:
                    self._settle_write(conn, fix_id, None, datetime.now(UTC))
            except Exception as exc:
                log.error("Could not settle a requested command: %s", type(exc).__name__)
        return {"ok": outcome.ok, "output": shown}

    def _run_claimed(
        self, conn, fix_id: int, claimed: dict, used: str, timeout: int
    ) -> tuple[Outcome, str, int | None]:
        """Decide, run and record a claimed request: (outcome, the output shown, the step's
        position or None). The caller finishes the request whatever happens here."""
        assert self._shell is not None
        as_root = claimed["as_root"]
        finding_id = conn.execute(
            "SELECT finding_id FROM fixes WHERE id = ?", (fix_id,)
        ).fetchone()["finding_id"]
        secret = None
        try:
            loaded = ai_store.load_ai(conn, self._crypto_key)
            secret = loaded.config.api_key if loaded and loaded.config else None
        except Exception as exc:
            log.error("Could not read the API key to scrub: %s", type(exc).__name__)
        folder = self.fix_folder(conn, fix_id)  # the one value the decision and the run share
        try:
            verdict = self._decider.decide(
                Check(used, as_root, folder, fix_id, finding_id, "admin")
            )
            decision, why = verdict.decision, verdict.reason
        except Exception as exc:
            log.error("The decision point failed: %s", type(exc).__name__)
            decision, why = "refuse", "the decision could not be made."
        outcome: Outcome
        try:
            if decision != "allow":  # fail closed: only "allow" runs a command
                why = why if decision == "refuse" else "unknown decision."
                outcome = Outcome(refused_text(why), ok=False)
            else:
                check_command(used)
                outcome = host_outcome(
                    self._shell.run(
                        used,
                        timeout,
                        as_root=as_root,
                        cwd=folder,
                        fix_id=fix_id,
                    ),
                    timeout,
                )
        except Exception as exc:
            log.error("A requested command failed to run: %s", type(exc).__name__)
            outcome = Outcome(str(exc) if str(exc) else "The command could not run.", ok=False)
        text = str(outcome).replace(secret, REDACTED) if secret else str(outcome)
        shown = limit_text(redact(text), MAX_OUTPUT)
        position = None
        try:
            position = store.add_step(
                conn,
                fix_id,
                tool=ROOT_TOOL if as_root else "host_command",
                input=redact(json.dumps({"command": used}, separators=(",", ":"), sort_keys=True)),
                output=shown,
                ok=outcome.ok,
                now=datetime.now(UTC),
                running_only=False,
            )
        except Exception as exc:  # the command ran: say so, and still settle below
            log.error("Could not record a requested command's step: %s", type(exc).__name__)
            with contextlib.suppress(Exception):
                store.append_report(conn, fix_id, LOST_STEP)
        return outcome, shown, position

    def _settle_write(self, conn, fix_id: int, note: str | None, now: datetime) -> str | None:
        status = store.settle_waiting(conn, fix_id, now, note)
        if status == "done":
            verify.begin(conn, fix_id, now)
        return status

    async def settle(self, fix_id: int, note: str | None = None) -> str | None:
        """End a waiting fix once its requests are decided: done if any command (as the user
        or as root) exited 0, else failed, with `note` (why the rest was skipped) first.
        Verification begins now, not when the run ended. Returns the status, or None when the
        fix was not waiting."""
        now = datetime.now(UTC)

        return await self._db(lambda conn: self._settle_write(conn, fix_id, note, now))

    async def maintain(self, now: datetime, opts: Options) -> None:
        """What the runner does each tick: skip the requests nobody decided within
        `REQUEST_KEEP` and settle their fixes, then remove the copies updates kept."""
        try:
            if not self.busy():  # a command may be running: settle nothing under it
                due = await self._db(lambda c: store.expired_waiting(c, now))
                for fix_id in due:
                    await self._db(lambda c, fid=fix_id: store.skip_pending(c, fid, now))
                    await self.settle(fix_id, SKIPPED_EXPIRED)
        except Exception as exc:
            log.error("Could not expire command requests: %s", type(exc).__name__)
        try:
            if not self.busy():  # a settle that failed part way left nothing to decide
                for fix_id in await self._db(store.stuck_waiting):
                    await self.settle(fix_id)
        except Exception as exc:
            log.error("Could not settle stuck fixes: %s", type(exc).__name__)
        try:
            await self.probe_tools()  # at most once a day
        except Exception as exc:
            log.error("Could not probe the host's tools: %s", type(exc).__name__)
        try:
            await self.discard_expired(now, opts)
        except Exception as exc:
            log.error("Could not remove kept copies: %s", type(exc).__name__)

    def _on_request(
        self, fix_id: int, command: str, reason: str, as_root: bool, source: str
    ) -> None:
        """Store a command the agent asked to have run (or the decision point sent on): from
        the tool's thread. Nothing is stored once the fix was stopped."""
        if self._stopping:
            return
        now = datetime.now(UTC)
        self._with_db(
            lambda c: store.add_request(
                c,
                fix_id,
                command,
                redact(reason),
                as_root=as_root,
                source=source,
                now=now,  # type: ignore[arg-type]
            )
        )

    async def _finish(
        self,
        fix_id: int,
        status: str,
        report: str,
        *,
        ran_out: str | None = None,
        outcome: str | None = None,
        reason: str | None = None,
    ) -> bool:
        now = datetime.now(UTC)

        def write(conn) -> bool:
            ended = store.finish(
                conn,
                fix_id,
                status,  # type: ignore[arg-type]
                report,
                now,
                ran_out=ran_out,  # type: ignore[arg-type]
                outcome=outcome,  # type: ignore[arg-type]
                reason=reason,
            )
            if ended and status == "done":
                verify.begin(conn, fix_id, now)  # watched by the runner from here
            return ended

        return await self._db(write)

    def _still_acting(self, report: str) -> str:
        """`report`, plus a sentence when an action's thread is still at work (its tool call
        was answered, by logpose's tool timeout, before the action ended)."""
        return f"{report} {STILL_ACTING}" if self._action_lock.locked() else report

    def _cut_short(self, report: str) -> str:
        """`report`, plus a sentence for each action the fix was stopped in the middle of."""
        notes = [
            f"A `{args.get('action')}` was in progress and may have completed."
            if name == "container_action"
            else "A command was running and was stopped, with everything it started."
            if name == "host_command"
            else "A clean-up was in progress and may have completed."
            for _, name, args in self._pending
            if name in ACTION_TOOL_NAMES
        ]
        if not notes:
            return self._still_acting(report)
        return " ".join([report, *notes])

    async def check_host(self, *, force: bool = False) -> str | None:
        """Why host commands can't run, or None when they can. Probed (in a thread, never on
        a page load) at startup, and again at most once a minute while it says no."""
        if self._shell is None:
            return self._host_reason
        now = datetime.now(UTC)
        due = self._host_checked is None or (
            self._host_reason is not None and now - self._host_checked >= HOST_RECHECK
        )
        if force or due:
            self._host_checked = now
            try:
                self._host_reason = await asyncio.to_thread(self._shell.available)
            except Exception as exc:
                log.error("Could not check host commands: %s", type(exc).__name__)
                self._host_reason = "Vegapunk couldn't check whether it can run host commands."
            root_only = getattr(self._shell, "root_only", None)
            self._root_only = root_only if self._host_reason is None else None
        return self._host_reason

    @property
    def root_only(self) -> str | None:
        """Why host commands can't run as the user while approved root requests can
        (root-only mode, e.g. Docker Desktop's VM); None otherwise."""
        return self._root_only

    async def probe_tools(self, *, force: bool = False) -> HostTools | None:
        """Look at what the host has, as the configured user: at startup and once a day. A
        failure is logged by type only and keeps the earlier answer; output that doesn't
        parse makes it unknown. Kept in memory, never stored."""
        if self._shell is None or self._host_reason is not None:
            return self._tools
        now = datetime.now(UTC)
        if not force and self._probed_at and now - self._probed_at < PROBE_EVERY:
            return self._tools
        if self.busy():
            return self._tools  # not while a fix or a command is at work: the next tick tries
        shell = self._shell

        def probe() -> tuple[bool, HostTools | None]:
            try:
                with self.hold_action():  # no fix starts, and no command runs, meanwhile
                    return True, shell.probe()
            except ExecutorBusy:
                return False, None

        try:
            ran, tools = await asyncio.to_thread(probe)
            if ran:
                self._probed_at, self._tools = now, tools
        except Exception as exc:
            self._probed_at = now
            log.error("Could not probe the host's tools: %s", type(exc).__name__)
        return self._tools

    @property
    def host_tools(self) -> HostTools | None:
        return self._tools

    def host_line(self, cwd: str | None) -> str:
        """The line about the host's tools for a host fix's prompts; empty when host commands
        can't run here."""
        if self._shell is None or self._host_reason is not None:
            return ""
        return host_line(self._tools, cwd, self._root_only)

    def fix_folder(self, conn, fix_id: int) -> str | None:
        """Where a host fix's commands start: the Compose folder of its finding's container,
        read again from Docker (nothing is stored); None when it's about the host or gone."""
        row = conn.execute(
            "SELECT f.subject FROM fixes x JOIN findings f ON f.id = x.finding_id WHERE x.id = ?",
            (fix_id,),
        ).fetchone()
        return folder_for(self._docker, row["subject"] if row else None)

    def host_identity(self) -> dict | None:
        """Who host commands run as, for Settings; None while unknown (no shell, not probed,
        or Vegapunk runs as the image's own user)."""
        tools = self._tools
        if self._shell is None or tools is None or self._host_reason is not None:
            return None
        if self._root_only is not None:  # the probe ran as root: it names no user
            return None
        uid, gid = self._shell.identity
        return {"user": tools.user, "uid": uid, "gid": gid, "home": tools.home or None}

    @property
    def host_reason(self) -> str | None:
        """The last known reason host commands can't run (None: they can), without probing."""
        return self._host_reason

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

    # ---- copies updates kept
    async def discard_expired(self, now: datetime, opts: Options) -> int:
        """Remove the copies updates kept once their time is up: `ROLLBACK_KEEP` after
        the fix was verified, or after it ended when it cannot be verified (a daily-check
        finding). A pending or not verified fix keeps its copy until the administrator rolls
        back or discards it. Skipped while a fix or another action is at work, and tried
        again at the next tick. Returns how many were removed."""
        if self.busy():
            return 0
        due = await self._db(lambda c: store.expired_rollbacks(c, now, ROLLBACK_KEEP))
        # One that failed is tried again an hour later, not every tick (each try is a step).
        due = [
            (fid, kept)
            for fid, kept in due
            if now - self._discard_failed.get(fid, now - DISCARD_RETRY) >= DISCARD_RETRY
        ]
        if not due:
            return 0
        own_id = await self.refresh_own_id()
        stop_timeout = DOCKER_STOP_TIMEOUT
        keep = ROLLBACK_KEEP

        def discard(fix_id: int, kept: str) -> bool:
            try:
                with self.hold_action():
                    try:
                        out = self._actions.discard_rollback(
                            kept, stop_timeout=stop_timeout, own_id=own_id
                        )
                    except DockerError as exc:
                        out = Outcome(str(exc), ok=False)
            except ExecutorBusy:
                return False
            ok = bool(getattr(out, "ok", False))
            gone = ok or out == KEPT_GONE
            conn = connect(self._settings.db_path)
            try:
                store.add_step(
                    conn,
                    fix_id,
                    tool="discard_rollback",
                    input=json.dumps({"container": kept}, separators=(",", ":")),
                    output=f"{expiry_text(keep)} {out}",
                    ok=ok,
                    now=datetime.now(UTC),
                    running_only=False,
                )
                if gone:
                    store.set_rollback_container(conn, fix_id, None)
            finally:
                conn.close()
            return gone

        removed = 0
        for fix_id, kept in due:
            if self.busy():
                break
            if await asyncio.to_thread(discard, fix_id, kept):
                removed += 1
                self._discard_failed.pop(fix_id, None)
            elif not self.busy():
                self._discard_failed[fix_id] = now
        return removed

    # ---- the one running fix
    def running(self) -> bool:
        """A fix is starting or its run is live."""
        return self._starting or (self._task is not None and not self._task.done())

    def busy(self) -> bool:
        """A fix is starting or running, or an action (a fix's, even one that has ended, or
        a rollback) is still at work."""
        return self.running() or self._action_lock.locked()

    async def wait_for_action(self, timeout: float = ACTION_SETTLE) -> None:
        """Wait, at most `timeout` seconds, while only a short action (the host probe, a
        rollback) holds the action lock and no fix is running, so an approval doesn't lose
        a race to it. Returns at once when idle or when a fix is running."""
        end = time.monotonic() + timeout
        while not self.running() and self._action_lock.locked() and time.monotonic() < end:
            await asyncio.sleep(0.05)

    @contextlib.contextmanager
    def hold_action(self) -> Iterator[None]:
        """Hold the one action lock for an action outside a fix (a rollback or a discard),
        so no fix starts or acts meanwhile. Raises ExecutorBusy, without waiting, when an
        action already holds it."""
        if not self._action_lock.acquire(blocking=False):
            raise ExecutorBusy
        try:
            yield
        finally:
            self._action_lock.release()

    async def start(self, fix_id: int, config: AiConfig) -> None:
        """Mark an approved fix running and carry it out in the background. Does nothing
        when the fix is not approved; raises ExecutorBusy while another fix runs."""
        if self.busy():
            raise ExecutorBusy
        self._starting = True  # held across the await, so a second start cannot slip in
        try:
            if self._action_lock.locked():  # an administrator's command took it meanwhile
                raise ExecutorBusy
            now = datetime.now(UTC)
            if not await self._db(lambda c: store.start(c, fix_id, now)):
                return
            self._fix_id = fix_id
            self._stopping = False
            if self._shell is not None:
                self._shell.clear_stop()  # a Stop holds until the next fix starts
            self._pending = []
            self._acted = 0
            self._changed = 0
            self._pre_recorded = False
            self._gate = None
            self._ran_out = None
            self._outcome = self._reason = None
            self._answering = False
            self._task = asyncio.create_task(self._run(fix_id, config))
        finally:
            self._starting = False

    async def stop(self, fix_id: int) -> bool:
        """Stop the fix if it is the one running here. False when it is not, or when it
        ended on its own before the stop could be recorded."""
        if self._batch == fix_id:  # Run all: no further command starts
            self._batch_stop = True
        if self._batch == fix_id or (self._request is not None and self._request[0] == fix_id):
            # An administrator-run command: end its helper; the step says it was stopped
            # and the fix settles as usual.
            if self._shell is not None:
                self._shell.kill()
            return True
        task = self._task
        if self._fix_id != fix_id or task is None or task.done():
            return False
        self._stopping = True
        if self._shell is not None:
            self._shell.kill()  # a host command runs on a thread cancelling can't reach
        report = self._cut_short(STOPPED)
        if self._recorder is not None:
            self._recorder.set_outcome("stopped", STOPPED)
        task.cancel()
        # Recorded here, not only by the task, so it holds even if the cleanup is slow.
        stopped = await self._finish(fix_id, "stopped", report)
        with contextlib.suppress(TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(task), STOP_WAIT)
        return stopped

    async def shutdown(self) -> None:
        """Cancel the running fix, if any, and wait for its cleanup. It is marked failed as
        interrupted, as startup would have marked it."""
        if self._batch is not None:
            self._batch_stop = True  # Run all starts no further command
        if (self._request is not None or self._batch is not None) and self._shell is not None:
            # An administrator-run command, on a thread: kill again each time round, since
            # one may only have begun (or another taken the lock) after the last kill.
            for _ in range(int(STOP_WAIT * 10)):
                if self._request is None and self._batch is None:
                    break
                self._shell.kill()
                await asyncio.sleep(0.1)
        task = self._task
        if task is None or task.done():
            return
        if self._shell is not None:
            self._shell.kill()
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
            await self._finish(
                fix_id,
                status,
                report,
                ran_out=self._ran_out,
                outcome=self._outcome,
                reason=self._reason,
            )
        except Exception as exc:
            log.error("Could not record the end of a fix: %s", type(exc).__name__)

    def _context(
        self, conn, fix_id: int, secret: str | None = None
    ) -> tuple[dict | None, dict | None, dict, Prompts, dict[str, str]]:
        prompts = load_prompts(conn)
        fix = store.get(conn, fix_id)
        if fix is None:
            return None, None, {}, prompts, {}
        finding = get_finding(conn, fix["finding_id"]) if fix["finding_id"] else None
        sections: dict[str, str] = {}
        if finding is None:  # pruned: the fix keeps the finding's title
            finding = {"title": fix["finding_title"], "subject": fix["target_name"]}
        else:
            # Any fix about a container (a Docker clean-up included) gets the container's
            # history; a fix about the host gets the finding's earlier fixes only.
            now = datetime.now(UTC)
            subject = finding.get("subject")
            sections = {
                "fixes": history.fixes_text(
                    conn, finding["id"], subject, secret=secret, exclude_fix_id=fix_id
                ),
                "history": history.container_text(
                    conn, subject, now=now, secret=secret, exclude_finding_id=finding["id"]
                ),
            }
        if fix.get("approved_by") == "auto-fix":
            sections["approvable"] = AUTO_APPROVED
        return fix, Operator._host_facts(conn), finding, prompts, sections

    async def _execute(self, fix_id: int, config: AiConfig) -> tuple[str, str]:
        # The prompts are read once, with the fix: the whole run uses them.
        fix, host, finding, prompts, sections = await self._db(
            lambda c: self._context(c, fix_id, config.api_key)
        )
        if fix is None or not tool_names(fix["kind"]):
            return "failed", NOT_SUPPORTED
        own_id = None
        if fix["kind"] == "container":
            if not fix["target_id"]:
                return "failed", NOT_SUPPORTED
            own_id = await self.refresh_own_id()
            if own_id is not None and fix["target_id"] == own_id:
                return "failed", OWN_CONTAINER
        self._cwd = None
        if fix["kind"] == "host":
            reason = await self.check_host()
            if reason is not None:
                return "failed", reason
            self._cwd = await asyncio.to_thread(folder_for, self._docker, finding.get("subject"))
            sections = {**sections, "host_tools": self.host_line(self._cwd)}
        recorder = RunRecorder(
            self._settings.db_path,
            "fix",
            model=config.model,
            finding_id=fix["finding_id"],
            fix_id=fix_id,
            subject=fix["target_name"],
            fields=getattr(config, "fields", None),
        )
        self._recorder = recorder
        try:
            tracing = await self._db(run_tracing)
        except Exception as exc:  # tracing never stops a fix, even with no database at all
            log.warning("Could not read the trace settings: %s", type(exc).__name__)
            tracing = None
        try:
            async with recorder:
                status, report = await self._agent_run(
                    fix_id,
                    config,
                    host,
                    finding,
                    fix,
                    prompts,
                    recorder,
                    own_id,
                    sections,
                    tracing,
                )
                outcome = "timeout" if report.startswith(TIMEOUT) else status
                outcome = "done" if outcome == "waiting" else outcome
                recorder.set_outcome(outcome, None if status in ("done", "waiting") else report)
        finally:
            self._recorder = None
        return status, report

    async def _agent_run(
        self,
        fix_id: int,
        config: AiConfig,
        host,
        finding: dict,
        fix: dict,
        prompts: Prompts,
        recorder: RunRecorder,
        own_id: str | None = None,
        sections: dict[str, str] | None = None,
        tracing: Tracing | None = None,
    ) -> tuple[str, str]:
        text = ""
        # A throwaway database for logpose's run records, or traces.db while traced.
        with run_database(tracing, self._settings, SCRATCH_PREFIX) as db_path:
            agent: Agent | None = None
            try:
                opts = current(self._options)
                agent = self._agent(
                    config,
                    host,
                    finding,
                    fix,
                    db_path,
                    opts,
                    prompts,
                    own_id,
                    sections,
                    tracing,
                )
                pending = self._pending
                # a call to any other is refused, not a step
                own_tools = acting_tools(fix["kind"])
                recorder.add("request", prompts.fix_request)
                began = time.monotonic()
                conversation = Conversation()  # in memory: the outcome is asked in it after
                stream = agent.stream(
                    prompts.fix_request,
                    conversation=conversation,
                    **run_labels(tracing, recorder.run_id, "fix"),
                )
                said: list[str] = []  # the text of the turn under way
                async with aclosing(stream) as events:
                    async for event in events:
                        recorder.observe(event, final_text="answer")
                        if isinstance(event, TextDelta):
                            said.append(event.text)
                        elif isinstance(event, TurnEnd):
                            # What the agent wrote on its way, before calling tools: its notes,
                            # kept for the next proposal should this fix not work out.
                            note = "".join(said).strip()
                            said = []
                            if note and event.stop_reason == "tool_use":
                                recorder.add("notes", note, final=False)
                        # Saved as the run goes, so the page can show a fix live.
                        if isinstance(event, (ToolResult, TurnEnd)):
                            await recorder.flush()
                        if isinstance(event, ToolCall):
                            args = event.input if isinstance(event.input, dict) else {}
                            pending.append((event.id, event.name, args))
                        elif isinstance(event, ToolResult):
                            # Kept pending until its step is stored, so a stop meanwhile
                            # still says the action may have completed.
                            at = _find(pending, event.id)
                            call = pending[at] if at is not None else None
                            # The tool body records its own result (`_on_result`); here only
                            # what never reached it: a refusal, an error, logpose's timeout.
                            if call is not None and call[1] in own_tools and event.is_error:
                                await self._step(fix_id, call[1], call[2], event)
                            if at is not None:
                                del pending[at]
                        elif isinstance(event, RunEnd):
                            text = event.result.text or ""
                left = opts.fixes.time_limit.total_seconds() - (time.monotonic() - began)
                if not self._stopping:
                    answered = await self._ask_outcome(agent, conversation, recorder, left, tracing)
                    if answered is not None:
                        self._outcome = answered.outcome
                        self._reason = one_line(answered.reason)
            except AuthError:
                now = datetime.now(UTC)
                await self._db(lambda c: ai_store.mark_key_rejected(c, now))
                return "failed", KEY_REJECTED
            except ProviderError as exc:
                detail = scrub_secret(exc.message, config.api_key)
                if refused(exc.status_code, getattr(config, "fields", None) or {}):
                    now = datetime.now(UTC)
                    await self._db(lambda c: ai_store.mark_thinking_refused(c, now))
                    return "failed", REFUSED_TEXT.format(model=config.model, detail=detail)
                return "failed", f"The AI provider couldn't answer: {detail}"
            except RunTimeoutError:
                self._ran_out = "time"
                return "failed", self._cut_short(TIMEOUT)
            except MaxIterationsError:
                self._ran_out = "steps"
                return "failed", TOO_MANY_STEPS
            finally:
                if agent is not None:
                    with contextlib.suppress(Exception):
                        await agent.aclose()
        # The fix is done only if an action succeeded and its agent, asked afterwards, says the
        # change is in place: a command that worked may only have read, and what the model
        # writes is not evidence on its own. Structured output is not asked for while it works,
        # since some providers then answer at once without calling any tool. With no answer
        # (a provider error, one that doesn't parse), the successful action alone decides.
        report = text.strip()
        gate = self._gate
        if gate is not None and gate.acts_used_up:
            self._ran_out = "actions"
            word = "command" if fix["kind"] == "host" else "action"
            used = USED_ALL.format(all=all_of(gate.max_actions, word))
            report = f"{report}\n\n{used}" if report else used
        if await self._db(lambda c: store.pending_count(c, fix_id)):
            # Commands wait for the administrator: the fix ends when they are decided.
            return "waiting", self._still_acting(report or NO_REPORT)
        said = store.outcome_note(self._outcome, self._reason)
        if self._acted == 0:
            none = NO_COMMAND_WORKED if fix["kind"] == "host" else NO_ACTION
            first = f"{none}\n\n{said}" if said else none
            return "failed", self._still_acting(f"{first}\n\n{report}" if report else first)
        if said:  # the agent says the change isn't (all) in place
            return "failed", self._still_acting(f"{said}\n\n{report}" if report else said)
        report = report or NO_REPORT
        if self._changed == 0 and fix["kind"] == "container":
            report = f"{report}\n\n{NOTHING_CHANGED}"
        return "done", self._still_acting(report)

    async def _ask_outcome(
        self,
        agent: Agent,
        conversation: Conversation,
        recorder: RunRecorder,
        left: float,
        tracing: Tracing | None = None,
    ) -> FixOutcome | None:
        """Ask the agent, in the run's conversation, what its fix achieved: one fixed request,
        no tools, at most `OUTCOME_TURNS` turns and `OUTCOME_TIME_LIMIT` (never past the fix's
        own time limit, `left` seconds away). None when it wasn't asked or gave no usable
        answer; any failure is logged by its type and never ends the fix."""
        if left < OUTCOME_MIN_TIME:
            return None
        recorder.add("request", OUTCOME_REQUEST)
        output: FixOutcome | None = None
        self._answering = True
        try:
            async with asyncio.timeout(min(left, OUTCOME_TIME_LIMIT)):
                stream = agent.stream(
                    OUTCOME_REQUEST,
                    conversation=conversation,
                    output_type=FixOutcome,
                    **run_labels(tracing, recorder.run_id, "fix", 2),
                )
                turns = 0
                async with aclosing(stream) as events:
                    async for event in events:
                        recorder.observe(event)
                        if isinstance(event, TurnEnd):
                            turns += 1
                        if isinstance(event, RunEnd):
                            got = event.result.output
                            output = got if isinstance(got, FixOutcome) else None
                        elif turns >= OUTCOME_TURNS:
                            break  # it keeps calling tools: no answer
        except Exception as exc:  # by type only: the text may hold what the model wrote
            log.warning("Could not read a fix's outcome: %s", type(exc).__name__)
            output = None
        finally:
            self._answering = False
        if output is not None:
            recorder.add("answer", output.model_dump_json())
        await recorder.flush()
        return output

    def _agent(
        self,
        config: AiConfig,
        host,
        finding: dict,
        fix: dict,
        db_path: Path,
        opts: Options,
        prompts: Prompts,
        own_id: str | None = None,
        sections: dict[str, str] | None = None,
        tracing: Tracing | None = None,
    ) -> Agent:
        limits = opts.fixes
        stop_timeout = DOCKER_STOP_TIMEOUT
        # Longer than the Docker client can wait, so an action finishes (or fails on Docker's
        # side) before logpose gives up on the tool and the agent retries it. docker-py adds the
        # stop timeout to the client's read timeout (stop + margin): a slow stop or restart can
        # take 2 x stop + margin, and the tool gets 10 seconds more than that.
        floor = 2 * stop_timeout + CLIENT_MARGIN + TOOL_SLACK
        # An update (pull and recreate) or a clean-up has its own, longer deadline. logpose has
        # one tool timeout for every tool, so it is raised for the whole run of a fix that may
        # need one: the read tools end long before it on their own timeouts. Should logpose
        # give up on an action anyway (a fix the guess missed, or the run's own time limit),
        # the action's thread finishes it, records what it kept, and holds the executor busy
        # until then; a second action meanwhile is refused.
        if may_take_long(fix):
            floor = max(floor, ACTION_TIME_LIMIT + TOOL_SLACK)
        # A host command has its own limit, and is killed with its group when it passes it.
        command_timeout = HOST_COMMAND_TIMEOUT
        if fix["kind"] == "host":
            floor = max(floor, command_timeout + TOOL_SLACK)
        as_root = running_as_root()
        can_request = not as_root  # as root already, there is nothing to ask for
        tool_timeout = max(limits.tool_time_limit.total_seconds(), floor)
        reads = build_tools(
            self._settings.db_path,
            self._docker,
            interval=capture_interval(opts),
            started_at=self._started_at,
            host_mounted=self._settings.host_root is not None,
            repos=self._repos,
            options=opts,
            secret=config.api_key,
        )
        fix_id = fix["id"]
        reads_text, acts_text = fix_budget_texts(fix["kind"], limits.max_reads, limits.max_actions)
        gate = make_split_gate(
            (*TOOL_NAMES, RECALL_TOOL),
            acting_tools(fix["kind"]),
            max_reads=limits.max_reads,
            max_acts=limits.max_actions,
            reads_text=reads_text,
            acts_text=acts_text,
        )
        self._gate = gate
        acts = build_action_tools(
            self._actions,
            kind=fix["kind"],
            container_id=fix["target_id"],
            stop_timeout=stop_timeout,
            token=str(fix_id),
            own_id=own_id,
            lock=self._action_lock,
            on_outcome=lambda *result: self._on_result(fix_id, *result),
            before_update=lambda kept, policy: self._before_update(fix_id, kept, policy),
            allowed=AUTO_ACTIONS if fix.get("approved_by") == "auto-fix" else None,
            shell=self._shell if fix["kind"] == "host" else None,
            command_timeout=command_timeout,
            secret=config.api_key,
            decider=self._decider,
            cwd=self._cwd,
            on_request=lambda *request: self._on_request(fix_id, *request),
            fix_id=fix_id,
            finding_id=fix.get("finding_id"),
            can_request_root=can_request,
            user_is_root=as_root,
            as_user=self._root_only is None,
            # An action call that did not act gives its place in the budget back.
            on_refused=gate.refund_action,
        )
        return build_agent(
            self._make_agent,
            config=config,
            system=build_fix_prompt(host, prompts, finding, fix, **(sections or {})),
            tools=[*reads, *acts],
            on_tool_call=with_requests(gate, lambda: self._answering),
            max_iterations=limits.max_steps,
            max_tokens=limits.max_tokens,
            run_timeout=limits.time_limit.total_seconds(),
            db_path=db_path,
            session_ttl=None,
            tool_timeout=tool_timeout,
            context=opts.context,
            # A fix acts on what it read: every earlier output in full, never a pointer.
            pointers=False,
            # Its calls run one at a time, in the order asked: the actions share one lock,
            # and a second one in the same turn would otherwise be refused as busy.
            one_tool_at_a_time=True,
            tracing=tracing,
        )

    def _before_update(self, fix_id: int, kept: str, policy: dict | None) -> None:
        """Record where an update is about to keep the original, before it is renamed: should
        Vegapunk stop in the middle, the fix still says where the original is."""
        self._with_db(lambda c: store.set_rollback_container(c, fix_id, kept, None, policy))
        self._pre_recorded = True

    def _on_result(self, fix_id: int, name: str, args: dict, outcome: str, shown: str) -> None:
        """Record one result of an action tool, on the action's own thread, before the tool
        answers: so it is recorded, and counted, even when logpose stopped waiting for the
        tool or the fix was stopped while the action ran. The one place actions are counted."""
        ok = bool(getattr(outcome, "ok", True))
        if name == "host_command" and ok or ok and succeeded(str(outcome)):
            self._acted += 1
            if str(outcome) != UP_TO_DATE:
                self._changed += 1
        kept = getattr(outcome, "rollback_container", None)
        pre_recorded, self._pre_recorded = self._pre_recorded, False

        def write(conn) -> None:
            if kept:
                store.set_rollback_container(
                    conn,
                    fix_id,
                    kept,
                    getattr(outcome, "new_container_id", None),
                    getattr(outcome, "restart_policy", None),
                )
            elif pre_recorded:  # the update failed and put the original back
                store.set_rollback_container(conn, fix_id, None)
            store.add_step(
                conn,
                fix_id,
                tool=name,
                # Redacted: a command can carry a secret as well as its output can.
                input=redact(json.dumps(args, separators=(",", ":"), sort_keys=True, default=str)),
                output=shown,
                ok=ok,
                now=datetime.now(UTC),
                running_only=False,
            )

        self._with_db(write)

    async def _step(self, fix_id: int, name: str, args: dict, event: ToolResult) -> None:
        content = event.content if isinstance(event.content, str) else json.dumps(event.content)
        text = redact(json.dumps(args, separators=(",", ":"), sort_keys=True, default=str))
        now = datetime.now(UTC)
        await self._db(
            lambda c: store.add_step(
                c, fix_id, tool=name, input=text, output=content, ok=not event.is_error, now=now
            )
        )


def running_as_root() -> bool:
    """Vegapunk itself runs as root (set on purpose): its commands already do."""
    return os.getuid() == 0


def acting_tools(kind: str) -> tuple[str, ...]:
    """The tools of `kind` that act (and count against the action budget)."""
    return tuple(n for n in tool_names(kind) if n in ACTION_TOOL_NAMES)


def with_requests(
    gate: Callable[[Any], str | None], answering: Callable[[], bool] = lambda: False
) -> Callable[[Any], str | None]:
    """`request_root` runs nothing, so it uses neither budget: any number of requests. While
    the outcome is asked for (`answering`), every call is refused, requests included."""

    def check(call: Any) -> str | None:
        if answering():
            return NO_TOOLS_NOW
        return None if call.name == "request_root" else gate(call)

    return check


def one_line(text: str) -> str:
    """The agent's reason as one plain line."""
    return " ".join(str(text or "").split())


_LONG = re.compile(r"\b(?:updat|upgrad|pull|recreat)", re.IGNORECASE)


def may_take_long(fix: dict) -> bool:
    """Whether a fix may run an action that takes minutes: any Docker clean-up, or a
    container fix whose prompt mentions updating. A guess that only sets how long logpose
    waits for a tool; it never decides what the agent may do."""
    return fix.get("kind") == "docker" or bool(_LONG.search(fix.get("prompt") or ""))


def _find(pending: list[tuple[str, str, dict]], id: str) -> int | None:
    """Where the call a result answers is in `pending`: the oldest with its id, else the
    oldest of all (as `watch.investigate._take` picks, without removing it)."""
    for i, call in enumerate(pending):
        if call[0] == id:
            return i
    return 0 if pending else None
