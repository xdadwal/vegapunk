"""One investigation: a logpose run with the read-only tools that answers in a fixed shape.

The run has two phases in one in-memory conversation. First the agent investigates with its
tools and writes its conclusions in plain text, asked for no shape: asked for structured output
from the start, some providers answer at once without calling a single tool. Then a fixed
follow-up asks for the answer in the required shape.

The model may only cite log lines. Every cited line is checked against the redacted
`container_logs` output the tools returned during this run, for the finding's own container,
and is kept only if it is one whole line of it. Nothing here is stored: the runner stores the
drafts, adding the rule's own fact line to a finding about the signal's subject.
"""

import asyncio
import contextlib
import logging
import re
import tempfile
from collections.abc import Callable, Collection, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from logpose import (
    Agent,
    AuthError,
    Conversation,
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

from vegapunk.ai.gate import make_gate
from vegapunk.ai.operator import RECALL_TOOL, build_agent, default_make_agent
from vegapunk.ai.prompt import build_investigation_prompt, build_proposal_prompt
from vegapunk.ai.redact import redact, scrub_secret
from vegapunk.ai.store import AiConfig
from vegapunk.ai.tools import TOOL_NAMES, build_tools
from vegapunk.config import Settings
from vegapunk.fixes.store import MAX_PROMPT, MAX_SUMMARY, FixDraft, Kind
from vegapunk.github.access import RepoAccess
from vegapunk.host.docker import DockerHost
from vegapunk.timefmt import z
from vegapunk.watch.findings import (
    MAX_DIAGNOSIS,
    MAX_EVIDENCE_LINES,
    MAX_EVIDENCE_TEXT,
    MAX_FIX,
    MAX_TITLE,
    EvidenceLine,
    FindingDraft,
)
from vegapunk.watch.rules import Signal

log = logging.getLogger(__name__)

SCRATCH_PREFIX = "vegapunk-check-"  # the run's temporary directory; the runner sweeps leftovers

MAX_ITERATIONS = 10
MAX_TOOL_CALLS = 20
MAX_TOKENS = 4_096
RUN_TIMEOUT = 300  # seconds, for both phases together (and for each one inside logpose)
MAX_FINDINGS = 5
MIN_LINE = 12  # characters, after the timestamp: shorter lines say too little to be evidence
HOST = "host"
LOGS_TOOL = "container_logs"

# Docker's own timestamp at the start of every line (host/docker.py reads with timestamps).
_STAMPED = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})) (.*)$"
)
_OMITTED = "[earlier output omitted:"  # limit_text's note; the line after it is cut

AgentFactory = Callable[..., Agent]


class InvestigationError(Exception):
    """The run did not produce an answer. `code` is one of key_rejected, provider_error,
    timeout, too_many_steps, unsupported, error; `message` is safe to store and show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ReportedFix(BaseModel):
    kind: str
    summary: str
    prompt: str


class ReportedFinding(BaseModel):
    """One finding as the model writes it. Lengths are enforced after parsing: strict JSON
    schemas may reject `maxLength`."""

    subject: str
    title: str
    diagnosis: str
    log_lines: list[str]
    suggested_fix: str
    fix: ReportedFix | None = None


class CheckReport(BaseModel):
    findings: list[ReportedFinding]


@dataclass(frozen=True)
class InvestigationAgentFactory:
    """Builds the agent for one check. It carries the saved provider settings, so
    `investigate` always knows the key to scrub from error text (`secret`)."""

    config: AiConfig = field(repr=False)  # holds the API key
    settings: Settings
    docker: DockerHost
    started_at: datetime
    host: dict | None
    make_agent: Callable[..., Agent] = default_make_agent
    repos: RepoAccess | None = None

    @property
    def secret(self) -> str | None:
        return self.config.api_key

    def __call__(
        self,
        db_path: Path,
        *,
        focus_summary: str | None = None,
        open_subjects: Sequence[str] = (),
        finding: dict | None = None,
    ) -> Agent:
        """With `finding`, the agent is asked for a fix to that finding instead of a check."""
        system = (
            build_proposal_prompt(self.host, self.config.instructions, finding)
            if finding is not None
            else build_investigation_prompt(
                self.host,
                self.config.instructions,
                focus_summary=focus_summary,
                open_subjects=open_subjects,
            )
        )
        return build_agent(
            self.make_agent,
            config=self.config,
            system=system,
            tools=build_tools(
                self.settings.db_path,
                self.docker,
                interval=self.settings.capture_interval,
                started_at=self.started_at,
                host_mounted=self.settings.host_root is not None,
                repos=self.repos,
            ),
            on_tool_call=make_gate((*TOOL_NAMES, RECALL_TOOL), MAX_TOOL_CALLS),
            max_iterations=MAX_ITERATIONS,
            max_tokens=MAX_TOKENS,
            run_timeout=RUN_TIMEOUT,
            db_path=db_path,
            session_ttl=None,
        )


def investigation_agent_factory(
    *,
    config: AiConfig,
    settings: Settings,
    docker: DockerHost,
    started_at: datetime,
    host: dict | None,
    make_agent: Callable[..., Agent] = default_make_agent,
    repos: RepoAccess | None = None,
) -> InvestigationAgentFactory:
    """The factory `investigate` calls once, with a throwaway database path and what the
    prompt needs to know about this check."""
    return InvestigationAgentFactory(config, settings, docker, started_at, host, make_agent, repos)


_NOT_GIVEN: Any = object()


def _secret_for(agent_factory: AgentFactory, secret: str | None) -> str | None:
    """The key to scrub from errors: given explicitly, or carried by the factory. Never
    silently none: a factory without one must be paired with an explicit `secret=`."""
    if secret is not _NOT_GIVEN:
        return secret
    if isinstance(agent_factory, InvestigationAgentFactory):
        return agent_factory.secret
    raise TypeError(
        "investigate() needs the API key to scrub from errors: pass secret=... (None if no "
        "key is saved) or use investigation_agent_factory()."
    )


def _request(focus: Signal | None) -> str:
    if focus is None:
        return "Run the daily check of this host and its containers now."
    return f"Look into what the rule saw (subject `{focus.subject}`) now."


ANSWER_REQUEST = (
    "Now give what you found as the required list of findings. Use only what your tools "
    "returned above. In log_lines, copy whole lines exactly as container_logs returned them."
)


async def investigate(
    agent_factory: AgentFactory,
    *,
    focus: Signal | None,
    open_findings: list[dict],
    subjects: Collection[str],
    secret: str | None = _NOT_GIVEN,
) -> list[FindingDraft]:
    """Run one check and return its verified drafts (an empty list when nothing is wrong).

    `subjects` are the names a finding may be about: the current containers and "host".
    `secret` is the API key, removed from any error text; it comes from the factory made by
    `investigation_agent_factory` and must be given explicitly with any other factory.
    Raises InvestigationError, or TypeError when no key source was given.
    """
    secret = _secret_for(agent_factory, secret)
    open_subjects = sorted({str(f["subject"]) for f in open_findings if f.get("subject")})
    reads: dict[str, list[str]] = {}

    def keep_logs(name: str, args: dict, content: str) -> None:
        target = args.get("name")
        if name == LOGS_TOOL and isinstance(target, str):
            reads.setdefault(target, []).append(content)

    output = await run_structured(
        agent_factory,
        _request(focus),
        CheckReport,
        answer_request=ANSWER_REQUEST,
        secret=secret,
        on_result=keep_logs,
        focus_summary=focus.summary if focus else None,
        open_subjects=open_subjects,
    )
    if not isinstance(output, CheckReport):
        raise InvestigationError("error", "The check ended without an answer.")
    return _drafts(output, reads, focus=focus, subjects=subjects)


async def run_structured(
    agent_factory: AgentFactory,
    request: str,
    output_type: type[BaseModel],
    *,
    answer_request: str,
    secret: str | None,
    on_result: Callable[[str, dict, str], None] | None = None,
    **factory_kwargs: Any,
) -> BaseModel | None:
    """One run of a check-shaped agent that answers as `output_type`: its output, or None
    when it ended without one.

    Two phases in one conversation: `request` with no output shape, so the agent investigates
    with its tools, then `answer_request` asking for `output_type`. Tool calls in either phase
    pass the agent's one gate (MAX_TOOL_CALLS for the whole run); MAX_ITERATIONS and logpose's
    own run timeout apply to each phase, and RUN_TIMEOUT also bounds both phases together.
    `on_result(tool name, arguments, text)` sees each tool result that did not fail, in either
    phase. Errors become InvestigationError, with `secret` scrubbed from them."""
    output: BaseModel | None = None
    # logpose keeps no session here, but writes run records to its database: keep that
    # file in a directory that is deleted when the run ends.
    with tempfile.TemporaryDirectory(prefix=SCRATCH_PREFIX) as scratch:
        agent: Agent | None = None
        try:
            agent = built = agent_factory(Path(scratch) / "logpose.db", **factory_kwargs)
            conversation = Conversation()  # in memory only: both phases share it

            async def phase(prompt: str, shape: type[BaseModel] | None) -> BaseModel | None:
                # Tool calls awaiting their results, per phase: a phase ends with none left
                # open, and a result must never be matched to the other phase's call.
                pending: list[tuple[str, str, dict]] = []
                result: BaseModel | None = None
                stream = built.stream(prompt, conversation=conversation, output_type=shape)
                async with aclosing(stream) as events:
                    async for event in events:
                        if isinstance(event, ToolCall):
                            args = event.input if isinstance(event.input, dict) else {}
                            pending.append((event.id, event.name, args))
                        elif isinstance(event, ToolResult):
                            call = _take(pending, event.id)
                            if call is None or event.is_error or not isinstance(event.content, str):
                                continue
                            if on_result is not None:
                                on_result(call[1], call[2], event.content)
                        elif isinstance(event, RunEnd):
                            result = event.result.output
                return result

            async with asyncio.timeout(RUN_TIMEOUT):
                await phase(request, None)
                output = await phase(answer_request, output_type)
        except AuthError:
            raise InvestigationError(
                "key_rejected", "Your AI provider rejected the API key."
            ) from None
        except (StructuredOutputUnsupportedError, OutputValidationError, OutputRefusalError):
            raise InvestigationError(
                "unsupported",
                "Your AI provider couldn't give an answer in the shape checks need.",
            ) from None
        except ProviderError as exc:
            detail = scrub_secret(exc.message, secret)
            raise InvestigationError(
                "provider_error", f"The AI provider couldn't answer: {detail}"
            ) from None
        except (RunTimeoutError, TimeoutError):
            raise InvestigationError("timeout", "The check took too long.") from None
        except MaxIterationsError:
            raise InvestigationError("too_many_steps", "The check needed too many steps.") from None
        except Exception as exc:
            # By type only: an exception's text or traceback may hold container log text.
            log.error("A check hit a problem: %s", type(exc).__name__)
            raise InvestigationError("error", "The check hit a problem.") from None
        finally:
            if agent is not None:
                with contextlib.suppress(Exception):
                    await agent.aclose()
    return output


def _take(pending: list[tuple[str, str, dict]], id: str) -> tuple[str, str, dict] | None:
    """The call a result answers. logpose yields a turn's calls, then its results in the
    same order; ids may repeat across turns (or within one), so the oldest match wins."""
    for i, call in enumerate(pending):
        if call[0] == id:
            return pending.pop(i)
    return pending.pop(0) if pending else None


def _at(stamp: str) -> str | None:
    try:
        return z(datetime.fromisoformat(stamp))
    except ValueError:
        return None


def _index(texts: list[str]) -> dict[str, tuple[str, str | None]]:
    """Every whole, timestamped log line in `texts`, findable with or without its timestamp,
    mapped to (the line without its timestamp, that time)."""
    lines: dict[str, tuple[str, str | None]] = {}
    for text in texts:
        rows = text.split("\n")
        if rows and rows[0].startswith(_OMITTED):
            rows = rows[2:]  # the note, then a line cut at its start
        for row in rows:
            match = _STAMPED.match(row.strip())
            if not match:
                continue  # not a Docker log line: one of the tool's own sentences
            message = match.group(2).strip()
            if len(message) < MIN_LINE:
                continue
            entry = (message, _at(match.group(1)))
            lines.setdefault(row.strip(), entry)
            lines.setdefault(message, entry)
    return lines


def _evidence(cited: list[str], lines: dict[str, tuple[str, str | None]]) -> list[EvidenceLine]:
    kept: list[EvidenceLine] = []
    seen: set[tuple[str, str | None]] = set()
    for raw in cited:
        if not isinstance(raw, str):
            continue
        line = raw.strip()
        if "\n" in line or "\r" in line or line not in lines:
            continue
        message, at = lines[line]
        text = redact(message)[:MAX_EVIDENCE_TEXT]
        if (text, at) in seen:
            continue
        seen.add((text, at))
        kept.append(EvidenceLine("log", text, at))
        if len(kept) == MAX_EVIDENCE_LINES:
            break
    return kept


def _text(value: str, limit: int) -> str:
    return redact(value.strip())[:limit].strip()


def _fix(item: ReportedFinding) -> FixDraft | None:
    return fix_draft(item.subject, item.fix)


def fix_draft(subject: str, fix: ReportedFix | None) -> FixDraft | None:
    """The fix the model reported for a finding about `subject`, or None when it is dropped."""
    if fix is None:
        return None
    if fix.kind not in ("container", "host", "repository"):
        return None  # a kind we do not know drops the fix, not the report
    summary = _text(fix.summary, MAX_SUMMARY)
    prompt = _text(fix.prompt, MAX_PROMPT)
    if not summary or not prompt:
        return None
    if subject.strip() == HOST and fix.kind != "host":
        return None  # a finding about the host can only get a host fix
    return FixDraft(cast(Kind, fix.kind), summary, prompt)


def _drafts(
    report: CheckReport,
    reads: dict[str, list[str]],
    *,
    focus: Signal | None,
    subjects: Collection[str],
) -> list[FindingDraft]:
    known = set(subjects)
    drafts: list[FindingDraft] = []
    done: set[str] = set()
    for item in report.findings:
        subject = item.subject.strip()
        if subject not in known or subject in done:
            continue
        title = _text(item.title, MAX_TITLE)
        if not title:
            continue
        # A host finding has no container whose logs its lines must come from.
        lines = _index(reads.get(subject, [])) if subject != HOST else {}
        evidence = _evidence(item.log_lines, lines)
        has_rule_fact = focus is not None and focus.subject == subject
        if not evidence and not has_rule_fact:
            continue  # nothing shows it really happened
        done.add(subject)
        drafts.append(
            FindingDraft(
                subject=subject,
                title=title,
                diagnosis=_text(item.diagnosis, MAX_DIAGNOSIS),
                suggested_fix=_text(item.suggested_fix, MAX_FIX),
                evidence=tuple(evidence),
                fix=_fix(item),
            )
        )
        if len(drafts) == MAX_FINDINGS:
            break
    return drafts
