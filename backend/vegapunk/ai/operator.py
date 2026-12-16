"""The agent: one chat answer at a time, built fresh from the saved settings.

`Operator.chat` is an async generator of small dicts (the stream the browser reads). Every
check that can fail happens before its first event, so a caller that pulls one event first
can turn those failures into proper HTTP errors before any response starts.

`Operator.start_answer` runs `chat` in a task of its own, an `Answer`, which outlives the
request that started it: leaving the page or refreshing does not stop it, any number of
readers can follow it, and only `stop` (or `shutdown`) cancels it.
"""

import asyncio
import contextlib
import logging
import re
import secrets
import sqlite3
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from logpose import (
    Agent,
    AuthError,
    LogposeError,
    MaxIterationsError,
    ProviderError,
    RunEnd,
    RunTimeoutError,
    SessionBusyError,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolDef,
    ToolResult,
    Tracing,
)

from vegapunk.ai import history, store
from vegapunk.ai.gate import make_gate, with_web_budget
from vegapunk.ai.prompt import build_system_prompt, build_title_request
from vegapunk.ai.prompts_store import Prompts, load_prompts
from vegapunk.ai.reasoning import REFUSED_TEXT, refused
from vegapunk.ai.redact import limit_text, redact, scrub_secret
from vegapunk.ai.store import AiConfig
from vegapunk.ai.tools import TOOL_NAMES, build_tools
from vegapunk.api.payloads import NAME
from vegapunk.api.queries import container_row_by_name
from vegapunk.capture.hosts import LOCAL_HOST_ID, host_by_key, shown_name
from vegapunk.config import Settings
from vegapunk.db import connect
from vegapunk.github.access import RepoAccess
from vegapunk.github.store import load_token
from vegapunk.host.docker import DockerHost
from vegapunk.options import Options, OptionStore, capture_interval, current
from vegapunk.runs.recorder import RunRecorder
from vegapunk.trace.runs import run_labels
from vegapunk.trace.store import load_tracing
from vegapunk.watch.findings import get_finding
from vegapunk.web.client import WebClient
from vegapunk.web.tools import WebRun, build_web_tools, load_web_run

log = logging.getLogger(__name__)

SESSION_TTL = timedelta(days=365)
# A title: a few words, with room for a model that thinks first; and how long it may take.
TITLE_MAX_TOKENS = 256
TITLE_TIME_LIMIT = 30  # seconds
# Events an answer keeps for readers who join late. Past it, step events are left out of the
# record (live readers still get them) and text is merged into one event, so no text is lost.
MAX_EVENTS = 5_000
THINKING_CAP = 20_000  # characters of an answer's thinking returned with the history
TITLE_ANSWER_CAP = 1_000  # characters of the answer kept for naming the conversation
# Swept with the checks' own leftovers (`watch.runner`), whose prefix this starts with.
TITLE_SCRATCH_PREFIX = "vegapunk-check-title-"
# logpose adds this read-only tool itself: it pages back through an earlier long tool result.
RECALL_TOOL = "recall_tool_output"
# A pointer threshold no tool output reaches: every output is sent in full.
NO_POINTERS = 1 << 40

CONVERSATION_ID = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
_RANGE_PHRASE = {
    "1h": "last hour",
    "6h": "last 6 hours",
    "24h": "last 24 hours",
    "7d": "last 7 days",
    "30d": "last 30 days",
}


def default_make_agent(**kwargs) -> Agent:
    return Agent("openai-compat", **kwargs)


def build_agent(
    make_agent: Callable[..., Agent],
    *,
    config: AiConfig,
    system: str,
    tools: list[ToolDef],
    on_tool_call: Callable[[Any], str | None],
    max_iterations: int,
    max_tokens: int,
    run_timeout: float,
    db_path: Path | str,
    session_ttl: timedelta | None,
    tool_timeout: float | None = None,
    title: bool = False,
    context: Any | None = None,
    pointers: bool = True,
    one_tool_at_a_time: bool = False,
    tracing: Tracing | None = None,
) -> Agent:
    """An agent for the saved provider, with every limit stated, traced only when `tracing`
    is given (trace export is on; never for a title or an eval).

    Shared by chat and by checks, so both reach the provider the same way. `session_ttl`
    None leaves it out (a check keeps no session). `tool_timeout` None leaves logpose's own
    limit in place. `context` (the options' `context` group) sets how much input logpose
    keeps; None leaves logpose's own defaults (a title, one short request).
    `pointers` False sends every earlier tool output in full, whatever
    `context.pointer_min_chars` says: for a check-shaped run, whose second phase must quote
    the first phase's log lines exactly (a pointer leaves it nothing to copy from), and for
    a fix, which acts on what it read.
    `one_tool_at_a_time` runs a turn's tool calls one after another, in the order asked
    (logpose's `max_concurrent_tools=1`): for a fix, whose actions take one lock and must
    run in order. Chat and checks keep logpose's own parallel tool calls.
    """
    kwargs: dict[str, Any] = {
        "model": config.model,
        "base_url": config.base_url,
        # "" and not None: an ambient LOGPOSE_API_KEY must never be sent.
        "api_key": config.api_key or "",
        "system": system,
        "tools": tools,
        "on_tool_call": on_tool_call,
        "max_iterations": max_iterations,
        "max_tokens": max_tokens,
        "run_timeout": run_timeout,
        "tracing": tracing,
        "db_path": str(db_path),
    }
    if session_ttl is not None:
        kwargs["session_ttl"] = session_ttl
    if tool_timeout is not None:
        kwargs["tool_timeout"] = tool_timeout
    if context is not None:
        kwargs |= {
            "context_window": context.window,
            "context_budget": context.budget,
            "compaction_threshold": context.compact_at,
            "compaction_target": context.compact_to,
            "pointer_min_chars": context.pointer_min_chars,
        }
    if not pointers:
        kwargs["pointer_min_chars"] = NO_POINTERS
    if one_tool_at_a_time:
        kwargs["max_concurrent_tools"] = 1
    # Thinking and effort: only the shapes measured for this server and model.
    fields = getattr(config, "title_fields" if title else "fields", None)
    if fields:
        kwargs["extra_body"] = dict(fields)
    return make_agent(**kwargs)


class OperatorOff(Exception):
    """No AI provider is saved, or the agent is switched off."""


class OperatorBusy(Exception):
    """An answer is already being written."""


class UnknownConversation(Exception):
    """No such conversation: malformed, absent, or deleted."""


class UnknownFinding(Exception):
    """No such finding to start a conversation about: absent, or pruned."""


class UnknownContainer(Exception):
    """No such container to start a conversation about: never seen, or pruned."""


class UnknownHost(Exception):
    """No such host to start a conversation about."""


def _name(args: dict) -> str | None:
    value = args.get("name")
    return value[:60] if isinstance(value, str) and value else None


def _query(args: dict) -> str | None:
    """A search's words as a label shows them: redacted, one line, no backticks, short."""
    value = args.get("query")
    if not isinstance(value, str):
        return None
    text = " ".join(redact(value).replace("`", "'").split())
    return text[:80] or None


def _page(args: dict) -> str | None:
    """A page's host and path as a label shows them, as `docs.example.org/guide`."""
    value = args.get("url")
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value.strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    text = redact(host + parts.path.rstrip("/")).replace("`", "'")
    return "".join(c for c in text if c.isprintable())[:80] or None


_COMMAND_CHARS = 200

_ACTION_DONE = {
    "start": "Started",
    "stop": "Stopped",
    "restart": "Restarted",
    "update": "Updated",
}

_CLEANUP_DONE = {
    "dangling_images": "Removed Docker's unused images",
    "build_cache": "Removed Docker's build cache",
}


def _command(args: dict) -> str | None:
    """A host command as a label shows it: redacted, on one line, no backticks, cut short."""
    value = args.get("command")
    if not isinstance(value, str):
        return None
    text = " ".join(redact(value).replace("`", "'").split())
    text = "".join(c for c in text if c.isprintable())
    if len(text) > _COMMAND_CHARS:
        text = text[:_COMMAND_CHARS].rstrip() + "…"
    return text or None


def _lines(args: dict, max_lines: int) -> int:
    value = args.get("lines", 100)
    if isinstance(value, int) and not isinstance(value, bool):
        return max(1, min(max_lines, value))
    return min(100, max_lines)


_HOST_METRIC = {
    "load1": "load",
    "load5": "load",
    "load15": "load",
    "cpu_core": "CPU per core",
    "swap_used": "swap",
    "swap_total": "swap",
    "fs_used": "filesystem use",
    "fs_total": "filesystem sizes",
    "fs_pct": "filesystem use",
    "disk_read": "disk reads",
    "disk_write": "disk writes",
    "net_rx": "network traffic received",
    "net_tx": "network traffic sent",
    "temp": "temperatures",
}


def step_label(name: Any, args: Any, max_lines: int | None = None) -> str:
    """What the agent did, in the past tense. Never raises: a tool call is announced before
    its arguments have been validated, so they can be anything. `max_lines` is the log line
    cap (`tools.max_log_lines`), the default when None."""
    try:
        if max_lines is None:
            max_lines = Options.defaults().tools.max_log_lines
        args = args if isinstance(args, dict) else {}
        target = _name(args)
        match name:
            case "host_overview":
                return "Read the host's CPU, memory and storage"
            case "list_containers":
                return "Read the status of the containers"
            case "container_details" if target:
                return f"Read the details of `{target}`"
            case "container_history" if target:
                return f"Read the history of `{target}`"
            case "container_metrics" if target:
                phrase = _RANGE_PHRASE.get(args.get("range", "1h"), "last hour")
                return f"Read the {phrase} of CPU and memory for `{target}`"
            case "host_metrics":
                return "Read the host's CPU, memory and storage history"
            case "repo_info" if target:
                return f"Read the repository and releases for `{target}`"
            case "repo_issues" if target:
                return f"Read the open issues of the repository for `{target}`"
            case "repo_files" if target:
                return f"Listed files in the repository for `{target}`"
            case "repo_file" if target:
                return f"Read a file from the repository for `{target}`"
            case "repo_search" if target:
                return f"Searched the code of the repository for `{target}`"
            case "repo_pulls" if target:
                return f"Read the pull requests of the repository for `{target}`"
            case "repo_pull" if target:
                number = args.get("number")
                if type(number) is int and 0 < number <= 1_000_000_000:
                    return f"Read pull request #{number} of the repository for `{target}`"
                return f"Read a pull request of the repository for `{target}`"
            case "host_details":
                return "Read the host's load, filesystems, disks, network and temperatures"
            case "host_history":
                metric, span = args.get("metric"), args.get("range", "1h")
                what = _HOST_METRIC.get(metric) if isinstance(metric, str) else None
                phrase = _RANGE_PHRASE.get(span) if isinstance(span, str) else None
                return f"Read the {phrase or 'last hour'} of {what or 'a host reading'}"
            case "container_logs" if target:
                return f"Read the last {_lines(args, max_lines)} log lines of `{target}`"
            case "web_search" if _query(args):
                return f"Searched the web for `{_query(args)}`"
            case "read_page" if _page(args):
                return f"Read `{_page(args)}`"
            case "recall_tool_output":
                return "Read earlier tool output"
            case "host_command":
                command = _command(args)
                return f"Ran `{command}`" if command else "Ran a command on the host"
            case "request_root":
                command = _command(args)
                return (
                    f"Asked to run `{command}` as root"
                    if command
                    else "Asked to run a command as root"
                )
            case "container_action":
                done = _ACTION_DONE.get(args.get("action"))  # type: ignore[arg-type]
                return f"{done} the container" if done else "Acted on the container"
            case "docker_cleanup":
                return _CLEANUP_DONE.get(args.get("what"), "Freed Docker's disk space")  # type: ignore[arg-type]
        return f"Ran {str(name)[:40]}"
    except Exception:
        return "Ran a tool"


HOST_SUBJECT = "Host"

_SHORT_RANGE = {"1h": "1 h", "6h": "6 h", "24h": "24 h", "7d": "7 d", "30d": "30 d"}

_SHORT = {
    "host_overview": "overview",
    "list_containers": "container list",
    "host_details": "details",
    "container_details": "details",
    "container_history": "history",
    "repo_info": "repository",
    "repo_issues": "issues",
    "repo_files": "repository files",
    "repo_file": "a repository file",
    "repo_search": "code search",
    "repo_pulls": "pull requests",
    "repo_pull": "a pull request",
    "recall_tool_output": "earlier output",
    "web_search": "web search",
    "read_page": "a web page",
    "docker_cleanup": "Docker clean-up",
    "host_command": "command",
    "request_root": "root request",
}

_HOST_TOOLS = {"host_overview", "list_containers", "host_details", "host_metrics", "host_history"}
WEB_SUBJECT = "Web"
_WEB_TOOLS = {"web_search", "read_page"}


def step_parts(name: Any, args: Any, max_lines: int | None = None) -> tuple[str | None, str]:
    """A tool call as what it was about and a short phrase, to group a run's steps: ("web",
    "200 log lines"), ("Host", "24 h metrics"). The subject is a container's name, "Host" for
    the host's own tools, or None (an action, earlier output). Never raises, as `step_label`."""
    try:
        if max_lines is None:
            max_lines = Options.defaults().tools.max_log_lines
        args = args if isinstance(args, dict) else {}
        target = _name(args)
        span = args.get("range", "1h")
        span = _SHORT_RANGE.get(span, "1 h") if isinstance(span, str) else "1 h"
        subject = (
            HOST_SUBJECT if name in _HOST_TOOLS else WEB_SUBJECT if name in _WEB_TOOLS else target
        )
        match name:
            case "host_metrics" | "container_metrics":
                return subject, f"{span} metrics"
            case "host_history":
                metric = args.get("metric")
                what = _HOST_METRIC.get(metric) if isinstance(metric, str) else None
                return subject, f"{span} of {what or 'a reading'}"
            case "container_logs":
                return subject, f"{_lines(args, max_lines)} log lines"
            case "container_action":
                action = args.get("action")
                return None, str(action)[:20] if isinstance(action, str) and action else "action"
        return subject, _SHORT.get(name, str(name)[:40]) if isinstance(name, str) else "a tool"
    except Exception:
        return None, "a tool"


class _StoreOnlyProvider:
    """Lets an Agent read and delete stored conversations with no AI provider configured."""

    name = "store-only"

    async def stream(self, req):  # pragma: no cover - never asked to answer
        raise LogposeError("This agent only reads stored conversations.")
        yield


def _fold(messages, max_lines: int | None = None) -> list[dict]:
    """Stored logpose messages as what a person saw: their questions, and the agent's
    answers with the steps it took folded in. `max_lines` as for `step_label`."""
    shown: list[dict] = []
    pending: dict[str, dict] = {}
    answer: dict | None = None
    for message in messages:
        if message.role == "user":
            texts = [b.text for b in message.content if b.type == "text"]
            for block in message.content:
                if block.type == "tool_result" and block.tool_use_id in pending:
                    pending[block.tool_use_id]["status"] = "failed" if block.is_error else "done"
            if texts:
                shown.append({"role": "user", "text": "\n".join(texts), "steps": []})
                answer = None
            continue
        if answer is None:
            answer = {"role": "assistant", "text": "", "steps": []}
            shown.append(answer)
        for block in message.content:
            if block.type == "text" and block.text:
                answer["text"] = (
                    f"{answer['text']}\n\n{block.text}" if answer["text"] else block.text
                )
            elif block.type == "thinking" and block.thinking:
                answer["thinking"] = answer.get("thinking", "") + block.thinking
            elif block.type == "tool_use":
                step = {"label": step_label(block.name, block.input, max_lines), "status": "done"}
                answer["steps"].append(step)
                pending[block.id] = step
    for item in shown:
        if item.get("thinking"):
            item["thinking"] = limit_text(redact(item["thinking"]), THINKING_CAP)
    return shown


def _error(code: str, message: str) -> dict:
    return {"type": "error", "code": code, "message": message}


_FINAL = ("done", "error")
_PROBLEM = ("error", "The agent hit a problem.")


class Answer:
    """One answer being written, in a task of its own.

    Every event is recorded (adjacent text merged into one event), so a reader who joins
    late gets what was said so far, then follows live. Readers come and go without
    affecting the answer.
    """

    def __init__(self, question: str = "") -> None:
        self.conversation_id: str | None = None
        self.question = question  # not in the stored history until the answer ends
        self._record: list[dict] = []
        self._followers: set[asyncio.Queue[dict | None]] = set()
        self._ended = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._final = False  # its last event (done or error) is out: only cleanup is left
        self._stopping = False

    @property
    def events(self) -> list[dict]:
        return list(self._record)

    @property
    def done(self) -> bool:
        return self._ended.is_set()

    @property
    def finished(self) -> bool:
        """Its last event (done or error) is out, so the run is stored: only cleanup is
        left. Becomes true before `done`."""
        return self._final

    def _publish(self, event: dict) -> None:
        self._final = self._final or event["type"] in _FINAL
        last = self._record[-1] if self._record else None
        kind = event["type"]
        if kind in ("text", "thinking") and last is not None and last["type"] == kind:
            # A new dict: a reader holding the old one must not see it change.
            self._record[-1] = {"type": kind, "text": last["text"] + event["text"]}
        elif event["type"] != "step" or len(self._record) < MAX_EVENTS:
            self._record.append(event)
        for queue in self._followers:
            queue.put_nowait(event)

    def _end(self) -> None:
        self._ended.set()
        for queue in self._followers:
            queue.put_nowait(None)

    async def subscribe(self) -> AsyncIterator[dict]:
        """What was said so far, then each new event until the answer ends."""
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        replay, ended = list(self._record), self.done
        if not ended:
            self._followers.add(queue)
        try:
            for event in replay:
                yield event
            if ended:
                return
            while (event := await queue.get()) is not None:
                yield event
        finally:
            self._followers.discard(queue)

    def cancel(self) -> bool:
        """Stop the answer. Cancels its task once only: a second cancel would cut short the
        cleanup the first one started. False when it has already ended."""
        if self.done:
            return False
        if not (self._final or self._stopping) and self._task is not None:
            self._stopping = True
            self._task.cancel()
        return True

    async def wait(self) -> None:
        await self._ended.wait()


class Operator:
    def __init__(
        self,
        settings: Settings,
        docker: DockerHost,
        crypto_key: bytes,
        started_at: datetime,
        make_agent: Callable[..., Agent] | None = None,
        repos: RepoAccess | None = None,
        options: OptionStore | None = None,
        make_web: Callable[[], WebClient] | None = None,
    ) -> None:
        self._repos = repos  # opens a container's linked GitHub repository for the tools
        self._make_web = make_web  # the web client, for web search while it is on
        # The settings file; each answer reads it once, when it starts.
        self._options = options
        self._settings = settings
        self._docker = docker
        self._crypto_key = crypto_key
        self._started_at = started_at
        self._make_agent = make_agent or default_make_agent
        self._lock = asyncio.Lock()
        self._active: dict[str, Answer] = {}  # conversation id -> its running answer
        self._running: set[Answer] = set()
        self._titling: set[asyncio.Task] = set()  # titles being written, after their answers

    # ---- database access from async code
    def _with_db(self, fn):
        conn = connect(self._settings.db_path)
        try:
            return fn(conn)
        finally:
            conn.close()

    async def _db(self, fn):
        return await asyncio.to_thread(self._with_db, fn)

    async def _existing(self, conversation_id: str) -> dict:
        if not CONVERSATION_ID.match(conversation_id):
            raise UnknownConversation
        found = await self._db(lambda c: store.get_conversation(c, conversation_id))
        if found is None:
            raise UnknownConversation
        return found

    def _store_agent(self) -> Agent:
        return Agent(
            _StoreOnlyProvider(),
            model="none",
            db_path=str(self._settings.conversations_path),
            tracing=None,
        )

    # ---- answers that outlive the request
    async def start_answer(
        self,
        message: str,
        conversation_id: str | None,
        finding_id: int | None = None,
        container: str | None = None,
        host: str | None = None,
    ) -> Answer:
        """Start answering in a task of its own; returns once the first event is out.

        Raises what `chat` raises before its first event (OperatorOff, UnknownConversation,
        UnknownFinding, UnknownContainer, UnknownHost, OperatorBusy), so no answer exists then.
        """
        answer = Answer(message)
        started = asyncio.get_running_loop().create_future()
        # Retrieved even if the caller is gone: no "exception was never retrieved".
        started.add_done_callback(lambda f: f.cancelled() or f.exception())
        answer._task = asyncio.create_task(
            self._produce(
                answer, self.chat(message, conversation_id, finding_id, container, host), started
            )
        )
        # A task cancelled before its first step never runs `_produce`'s own cleanup.
        answer._task.add_done_callback(lambda _: self._ended(answer, started))
        self._running.add(answer)
        # Shielded: a caller cancelled while waiting leaves the answer running.
        return await asyncio.shield(started)

    async def _produce(self, answer: Answer, events, started: asyncio.Future) -> None:
        try:
            try:
                first = await events.__anext__()
            except BaseException as exc:  # a check failed, or shutdown came first
                if not started.done():
                    if isinstance(exc, asyncio.CancelledError):
                        started.cancel()
                    else:
                        started.set_exception(exc)
                return
            answer.conversation_id = first["id"]
            answer._publish(first)
            self._active[first["id"]] = answer
            if not started.done():
                started.set_result(answer)
            async with aclosing(events):
                async for event in events:
                    answer._publish(event)
        except asyncio.CancelledError:
            # Stopped. `chat` has finished its cleanup and freed the agent by now.
            if not answer._final:
                answer._publish(_error("stopped", "Stopped."))
        except Exception:
            log.exception("An answer stopped unexpectedly")
            if not answer._final:
                answer._publish(_error(*_PROBLEM))
        finally:
            self._ended(answer, started)

    def _ended(self, answer: Answer, started: asyncio.Future) -> None:
        """Forget a finished answer. Safe to call twice."""
        if not started.done():
            started.cancel()
        if self._active.get(answer.conversation_id or "") is answer:
            del self._active[answer.conversation_id]
        self._running.discard(answer)
        if not answer.done:
            answer._end()

    def active(self, conversation_id: str) -> Answer | None:
        """The answer being written in this conversation, if one is."""
        return self._active.get(conversation_id)

    async def stop(self, conversation_id: str, wait: float = 5.0) -> bool:
        """Stop the answer being written in this conversation, and wait (up to `wait`
        seconds) for it to end. False when none is."""
        answer = self._active.get(conversation_id)
        if answer is None or not answer.cancel():
            return False
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(answer.wait(), wait)
        return True

    async def shutdown(self) -> None:
        """Stop every answer and wait for each to finish its cleanup."""
        running = [a for a in self._running if a._task is not None]
        for answer in running:
            answer.cancel()  # also one still in its checks
        if running:
            await asyncio.wait([a._task for a in running])
        titling = list(self._titling)
        for task in titling:
            task.cancel()
        if titling:
            await asyncio.wait(titling)

    # ---- the title
    def _title_soon(
        self,
        cid: str,
        was: str,
        config: AiConfig,
        question: str,
        answer: str,
        opts: Options,
        prompts: Prompts,
    ) -> None:
        """Ask the model to name a new conversation, in a task of its own: the answer is
        already complete, and nothing waits for the title. `opts` and `prompts` are the
        answer's."""
        task = asyncio.create_task(self._retitle(cid, was, config, question, answer, opts, prompts))
        self._titling.add(task)
        task.add_done_callback(self._titling.discard)

    async def _retitle(
        self,
        cid: str,
        was: str,
        config: AiConfig,
        question: str,
        answer: str,
        opts: Options,
        prompts: Prompts,
    ) -> None:
        """Replace the title `was` (the question, cut short) with one the model writes. Any
        failure leaves the title as it is: a title is never worth an error."""
        try:
            asked = await self._ask_title(cid, config, question, answer, opts, prompts)
            title = store.clean_title(asked)
            if title is not None and title != was:
                await self._db(lambda c: store.retitle_conversation(c, cid, title, was))
        except Exception as exc:
            # Only the kind of error: its text could carry the provider's words, or the key.
            log.warning("Could not write a title for a conversation (%s)", type(exc).__name__)

    async def _ask_title(
        self,
        cid: str,
        config: AiConfig,
        question: str,
        answer: str,
        opts: Options,
        prompts: Prompts,
    ) -> str:
        """One model turn with no tools and no stored session. logpose still writes run
        records to its database, so that file lives in a directory deleted afterwards. The
        run is recorded with its token use only."""
        recorder = RunRecorder(
            self._settings.db_path,
            "title",
            model=config.model,
            conversation_id=cid,
            keep_events=False,
            fields=getattr(config, "title_fields", None),
        )
        async with recorder:
            return await self._title_run(recorder, config, question, answer, opts, prompts)

    async def _title_run(
        self,
        recorder: RunRecorder,
        config: AiConfig,
        question: str,
        answer: str,
        opts: Options,
        prompts: Prompts,
    ) -> str:
        with tempfile.TemporaryDirectory(prefix=TITLE_SCRATCH_PREFIX) as scratch:
            agent = build_agent(
                self._make_agent,
                config=config,
                system=prompts.title,
                tools=[],
                on_tool_call=make_gate((), 0),
                max_iterations=1,
                max_tokens=TITLE_MAX_TOKENS,
                run_timeout=TITLE_TIME_LIMIT,
                db_path=Path(scratch) / "logpose.db",
                session_ttl=None,
                title=True,
            )
            try:
                result = await agent.run(build_title_request(question, answer))
                recorder.add_usage(result.usage, result.iterations)
                return result.text
            finally:
                with contextlib.suppress(Exception):
                    await agent.aclose()

    # ---- the answer
    async def chat(
        self,
        message: str,
        conversation_id: str | None,
        finding_id: int | None = None,
        container: str | None = None,
        host: str | None = None,
    ) -> AsyncIterator[dict]:
        """Answer `message` in a conversation.

        With `conversation_id`, that conversation continues; if it is about a finding or a
        container, that is its context and `finding_id` and `container` are ignored. Without
        one, `finding_id` asks about that finding, or `container` (a name) about that
        container, or `host` (a key) about that host: its conversation resumes if it has
        one, or one is started. If more than one is given, the first of those wins.
        """
        loaded = await self._db(lambda c: store.load_ai(c, self._crypto_key))
        if loaded is None or not loaded.active:
            raise OperatorOff
        existing = await self._existing(conversation_id) if conversation_id is not None else None
        about: dict | None = None
        if existing is None and finding_id is not None:
            existing, about = await self._db(lambda c: self._for_finding(c, finding_id))
        subject: dict | None = None
        if existing is None and about is None and container is not None:
            existing, subject = await self._db(lambda c: self._for_container(c, container))
        machine: dict | None = None
        if existing is None and about is None and subject is None and host is not None:
            existing, machine = await self._db(lambda c: self._for_host(c, host))
        if self._lock.locked():
            raise OperatorBusy
        async with self._lock:
            config = loaded.config
            opts = current(self._options)  # read once, for this answer and its title
            prompts = await self._db(load_prompts)  # likewise
            if existing is None and about is not None:
                title = store.make_title(f"About: {about['title']}")
                existing = await self._db(
                    lambda c: self._open_finding_conversation(c, about["id"], title)
                )
            if existing is None and subject is not None:
                title = store.make_title(f"About: {subject['name']}")
                existing = await self._db(
                    lambda c: self._open_container_conversation(c, subject["id"], title)
                )
            if existing is None and machine is not None:
                title = store.make_title(f"About: {machine['name']}")
                existing = await self._db(
                    lambda c: self._open_host_conversation(c, machine["id"], title)
                )
            # A conversation that starts with this question gets a title from the model once
            # it is answered. One about a finding or a container is named after its subject.
            name_it = existing is None and self._settings.agent_titles and opts.titles.enabled
            cid = existing["id"] if existing else secrets.token_urlsafe(32)
            title = existing["title"] if existing else store.make_title(message)
            if existing is None:
                await self._db(lambda c: store.add_conversation(c, cid, title, datetime.now(UTC)))
            else:  # to the top of History now, not only once a long answer ends
                await self._db(lambda c: store.touch_conversation(c, cid, datetime.now(UTC)))
            linked = existing["finding_id"] if existing else None
            yield {
                "type": "conversation",
                "id": cid,
                "title": title,
                "finding_id": linked,
                "container_name": existing["container_name"] if existing else None,
                "host_key": existing["host_key"] if existing else None,
                "host_name": existing["host_name"] if existing else None,
            }

            recorder = RunRecorder(
                self._settings.db_path,
                "chat",
                model=config.model,
                conversation_id=cid,
                keep_events=False,  # the conversation itself holds what was said
                fields=getattr(config, "fields", None),
            )
            async with recorder:
                agent: Agent | None = None
                try:
                    (
                        (facts, finding, about_container, about_host, sections),
                        web,
                        tracing,
                    ) = await self._db(
                        lambda c: (
                            self._context(c, cid, config.api_key),
                            self._web(c),
                            load_tracing(c),
                        )
                    )
                    tools = build_tools(
                        self._settings.db_path,
                        self._docker,
                        interval=capture_interval(opts),
                        started_at=self._started_at,
                        host_mounted=self._settings.host_root is not None,
                        repos=self._repos,
                        options=opts,
                        secret=config.api_key,
                    )
                    gate = make_gate((*TOOL_NAMES, RECALL_TOOL), opts.chat.max_lookups)
                    if web is not None:
                        run_web, github_token = web
                        web_gate = with_web_budget(
                            gate,
                            max_searches=opts.web.max_searches,
                            max_pages=opts.web.max_pages,
                            unattended=False,
                        )
                        tools += build_web_tools(
                            run_web,
                            unattended=False,
                            secrets=(config.api_key or "", github_token or ""),
                            options=opts,
                            refund=web_gate.refund,
                        )
                        gate = web_gate
                    agent = build_agent(
                        self._make_agent,
                        config=config,
                        system=build_system_prompt(
                            facts,
                            prompts,
                            finding,
                            about_container,
                            about_host,
                            web=web is not None,
                            **sections,
                        ),
                        tools=tools,
                        on_tool_call=gate,
                        max_iterations=opts.chat.max_steps,
                        max_tokens=opts.chat.max_tokens,
                        run_timeout=opts.chat.time_limit.total_seconds(),
                        db_path=self._settings.conversations_path,
                        session_ttl=SESSION_TTL,
                        context=opts.context,
                        # Its spans stay in conversations.db, beside the chat.
                        tracing=tracing,
                    )
                    labels: dict[str, str] = {}
                    max_lines = opts.tools.max_log_lines
                    step_ids: dict[str, str] = {}  # the provider's id -> ours, unique per answer
                    produced = False
                    said = ""  # the start of the answer, for the title
                    break_before_text = False
                    usage = None
                    async with agent.session(cid) as handle:
                        async with aclosing(
                            agent.stream(
                                message,
                                session=handle,
                                **run_labels(tracing, recorder.run_id, "chat"),
                            )
                        ) as events:
                            async for event in events:
                                recorder.observe(event)
                                if isinstance(event, TextDelta):
                                    if break_before_text and event.text.strip():
                                        yield {"type": "text", "text": "\n\n"}
                                        break_before_text = False
                                    produced = produced or bool(event.text.strip())
                                    if name_it and len(said) < TITLE_ANSWER_CAP:
                                        said += event.text
                                    yield {"type": "text", "text": event.text}
                                elif isinstance(event, ThinkingDelta):
                                    # The model's reasoning, shown folded above the answer.
                                    if event.text:
                                        yield {"type": "thinking", "text": event.text}
                                elif isinstance(event, ToolCall):
                                    # Servers may reuse (or omit) ids from one turn to the next.
                                    sid = f"s{len(step_ids) + 1}"
                                    step_ids[event.id] = sid
                                    labels[sid] = step_label(event.name, event.input, max_lines)
                                    break_before_text = produced
                                    yield self._step(sid, labels[sid], "running")
                                elif isinstance(event, ToolResult):
                                    sid = step_ids.get(event.id) or f"s{len(step_ids) + 1}"
                                    label = labels.get(sid) or step_label(event.name, {}, max_lines)
                                    yield self._step(
                                        sid, label, "failed" if event.is_error else "done"
                                    )
                                elif isinstance(event, RunEnd):
                                    usage = event.result.usage
                    if not produced:
                        recorder.set_outcome("failed", "The agent didn't answer. Try again.")
                        yield _error("empty", "The agent didn't answer. Try again.")
                    else:
                        yield {
                            "type": "done",
                            "usage": {
                                "input_tokens": usage.input_tokens if usage else 0,
                                "output_tokens": usage.output_tokens if usage else 0,
                            },
                        }
                        if name_it:
                            self._title_soon(cid, title, config, message, said, opts, prompts)
                except AuthError:
                    await self._db(lambda c: store.mark_key_rejected(c, datetime.now(UTC)))
                    recorder.set_outcome("failed", "Your AI provider rejected the API key.")
                    yield _error("key_rejected", "Your AI provider rejected the API key.")
                except ProviderError as exc:
                    detail = scrub_secret(exc.message, config.api_key)
                    said_it = f"The AI provider couldn't answer: {detail}"
                    if refused(exc.status_code, getattr(config, "fields", None) or {}):
                        now = datetime.now(UTC)
                        await self._db(lambda c: store.mark_thinking_refused(c, now))
                        said_it = REFUSED_TEXT.format(model=config.model, detail=detail)
                    recorder.set_outcome("failed", said_it)
                    yield _error("provider_error", said_it)
                except RunTimeoutError:
                    recorder.set_outcome("timeout", "The agent took too long to answer.")
                    yield _error("timeout", "The agent took too long to answer.")
                except MaxIterationsError:
                    said_it = "The agent needed too many steps. Try a narrower question."
                    recorder.set_outcome("failed", said_it)
                    yield _error("too_many_steps", said_it)
                except SessionBusyError:
                    recorder.set_outcome("failed", "The agent is already answering.")
                    yield _error("busy", "The agent is already answering.")
                except Exception:
                    log.exception("The agent hit a problem")
                    recorder.set_outcome("failed", "The agent hit a problem.")
                    yield _error("error", "The agent hit a problem.")
                finally:
                    if agent is not None:
                        with contextlib.suppress(Exception):
                            await agent.aclose()
                    try:
                        await self._db(
                            lambda c: store.touch_conversation(c, cid, datetime.now(UTC))
                        )
                    except Exception:
                        log.exception("Could not record the end of an answer")

    @staticmethod
    def _step(id: str, label: str, status: str) -> dict:
        return {"type": "step", "id": id, "label": label, "status": status}

    @staticmethod
    def _host_facts(conn) -> dict | None:
        row = conn.execute(
            "SELECT name, hostname, os FROM hosts WHERE id = ?", (LOCAL_HOST_ID,)
        ).fetchone()
        if row is None:
            return None
        return {"name": row["name"], "hostname": row["hostname"], "os": row["os"]}

    def _web(self, conn) -> tuple[WebRun, str | None] | None:
        """The web for one answer and the GitHub token to keep out of it, or None while web
        search is off."""
        run = load_web_run(conn, self._make_web)
        return None if run is None else (run, load_token(conn, self._crypto_key))

    @classmethod
    def _context(
        cls, conn, cid: str, secret: str | None = None
    ) -> tuple[dict | None, dict | None, dict | None, bool, dict[str, str]]:
        """The host's facts and, read fresh for every answer, the conversation's finding and
        its container (each None when it has none, or it was pruned), whether it is about the
        host, and the history sections: a finding's fixes and notes, a container's history."""
        row = conn.execute(
            "SELECT c.finding_id, c.host_id, k.name, k.image, k.state, k.health, k.restart_count, "
            "k.started_at, k.removed_at FROM conversations c "
            "LEFT JOIN containers k ON k.id = c.container_id WHERE c.id = ?",
            (cid,),
        ).fetchone()
        fid = row["finding_id"] if row else None
        container = None
        if row is not None and row["name"] is not None:
            container = {
                "name": row["name"],
                "image": row["image"],
                "state": row["state"],
                "health": row["health"],
                "restart_count": row["restart_count"],
                "started_at": row["started_at"],
                "removed": row["removed_at"] is not None,
            }
        finding = get_finding(conn, fid) if fid is not None else None
        about_host = row is not None and row["host_id"] is not None
        sections: dict[str, str] = {}
        if finding is not None:
            sections["fixes"] = history.fixes_text(
                conn, finding["id"], finding.get("subject"), secret=secret
            )
        if container is not None:
            sections["history"] = history.container_text(
                conn, container["name"], now=datetime.now(UTC), secret=secret
            )
        return cls._host_facts(conn), finding, container, about_host, sections

    @staticmethod
    def _for_host(conn, key: str) -> tuple[dict | None, dict]:
        """(its conversation or None, the host's id and what it is called). Raises
        UnknownHost."""
        row = host_by_key(conn, key)
        if row is None:
            raise UnknownHost
        return store.conversation_for_host(conn, row["id"]), {
            "id": row["id"],
            "name": shown_name(row) or "the host",
        }

    @staticmethod
    def _open_host_conversation(conn, host_id: int, title: str) -> dict:
        """The host's conversation, started now unless one appeared meanwhile."""
        try:
            store.add_conversation(
                conn, secrets.token_urlsafe(32), title, datetime.now(UTC), host_id=host_id
            )
        except sqlite3.IntegrityError:
            pass  # the host is gone (foreign key), or it already has one (unique index)
        found = store.conversation_for_host(conn, host_id)
        if found is None:
            raise UnknownHost
        return found

    @staticmethod
    def _for_container(conn, name: str) -> tuple[dict | None, dict]:
        """(its conversation or None, the container's id and name). The container is the live
        one with this name, else the one most recently removed. Raises UnknownContainer."""
        found = container_row_by_name(conn, name) if NAME.match(name) else None
        if found is None:
            raise UnknownContainer
        row = found[0]
        return store.conversation_for_container(conn, row["id"]), {
            "id": row["id"],
            "name": row["name"],
        }

    @staticmethod
    def _open_container_conversation(conn, container_id: str, title: str) -> dict:
        """The container's conversation, started now unless one appeared meanwhile. Raises
        UnknownContainer if the container was pruned since it was looked up."""
        try:
            store.add_conversation(
                conn, secrets.token_urlsafe(32), title, datetime.now(UTC), container_id=container_id
            )
        except sqlite3.IntegrityError:
            pass  # the container is gone (foreign key), or it already has one (unique index)
        found = store.conversation_for_container(conn, container_id)
        if found is None:
            raise UnknownContainer
        return found

    @staticmethod
    def _for_finding(conn, finding_id: int) -> tuple[dict | None, dict]:
        """(its conversation or None, the finding). Raises UnknownFinding."""
        found = get_finding(conn, finding_id)
        if found is None:
            raise UnknownFinding
        return store.conversation_for_finding(conn, finding_id), found

    @staticmethod
    def _open_finding_conversation(conn, finding_id: int, title: str) -> dict:
        """The finding's conversation, started now unless one appeared meanwhile. Raises
        UnknownFinding if the finding was pruned since it was looked up."""
        try:
            store.add_conversation(
                conn, secrets.token_urlsafe(32), title, datetime.now(UTC), finding_id=finding_id
            )
        except sqlite3.IntegrityError:
            pass  # the finding is gone (foreign key), or it already has one (unique index)
        found = store.conversation_for_finding(conn, finding_id)
        if found is None:
            raise UnknownFinding
        return found

    # ---- stored conversations
    async def conversation(self, conversation_id: str) -> dict:
        """The stored conversation's row. Raises UnknownConversation."""
        return await self._existing(conversation_id)

    async def history(self, conversation_id: str) -> list[dict]:
        await self._existing(conversation_id)
        agent = self._store_agent()
        try:
            max_lines = current(self._options).tools.max_log_lines
            return _fold(await agent.load_session(conversation_id), max_lines)
        finally:
            await agent.aclose()

    async def delete(self, conversation_id: str) -> None:
        await self._existing(conversation_id)
        if self._lock.locked():
            raise OperatorBusy
        async with self._lock:
            agent = self._store_agent()
            try:
                await agent.delete_session(conversation_id)
            finally:
                await agent.aclose()
            await self._db(lambda c: store.delete_conversation(c, conversation_id))
