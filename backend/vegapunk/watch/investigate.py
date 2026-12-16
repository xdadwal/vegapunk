"""One investigation: a logpose run with the read-only tools that answers in a fixed shape.

The run has two phases in one in-memory conversation. First the agent investigates with its
tools and writes its conclusions in plain text, asked for no shape: asked for structured output
from the start, some providers answer at once without calling a single tool. Then a fixed
follow-up asks for the answer in the required shape. The agent is built with logpose's
pointers off, so the second phase sees the first phase's tool output in full: a pointer in
place of the logs would leave it no lines to copy as evidence.

The model may only cite log lines. Every cited line is checked against the redacted
`container_logs` output the tools returned during this run (or a page of it read back with
`recall_tool_output`), for the finding's own container, and is kept only if it is one whole
line of it. Nothing here is stored: the runner stores the drafts, adding the
rule's own fact line to a finding about the signal's subject.
"""

import asyncio
import contextlib
import logging
import re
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
    Tracing,
    TurnEnd,
)
from pydantic import BaseModel

from vegapunk.ai.gate import RUN_BUDGET_USED, make_gate, with_web_budget
from vegapunk.ai.operator import RECALL_TOOL, build_agent, default_make_agent
from vegapunk.ai.prompt import build_investigation_prompt, build_proposal_prompt
from vegapunk.ai.prompts_store import DEFAULT_PROMPTS, SUBJECT, Prompts
from vegapunk.ai.reasoning import REFUSED_TEXT, refused
from vegapunk.ai.redact import redact, scrub_secret
from vegapunk.ai.store import AiConfig
from vegapunk.ai.tools import TOOL_NAMES, build_tools
from vegapunk.config import Settings
from vegapunk.fixes.store import MAX_PROMPT, MAX_SUMMARY, FixDraft, Kind
from vegapunk.fixes.verify import MAX_VERDICT_REASON, VERDICTS, CheckVerdict
from vegapunk.github.access import RepoAccess
from vegapunk.host.docker import DockerHost
from vegapunk.options import Options, capture_interval
from vegapunk.runs.recorder import RunRecorder
from vegapunk.timefmt import z
from vegapunk.trace.runs import run_database, run_labels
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
from vegapunk.web.tools import WebRun, build_web_tools

log = logging.getLogger(__name__)

# Most findings one check may report, and the shortest log line accepted as evidence.
MAX_FINDINGS = 5
MIN_EVIDENCE_LINE = 12

SCRATCH_PREFIX = "vegapunk-check-"  # the run's temporary directory; the runner sweeps leftovers

HOST = "host"
LOGS_TOOL = "container_logs"

# Docker's own timestamp at the start of every line (host/docker.py reads with timestamps).
_STAMPED = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})) (.*)$"
)
_OMITTED = "[earlier output omitted:"  # limit_text's note; the line after it is cut
# logpose's note at the end of a recalled page that stops before the output's end.
_RECALL_MORE = re.compile(r"\n\n\[Showing characters \d+-\d+ of \d+\. Call [^\n]*\]$")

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


class ReportedVerdict(BaseModel):
    """A daily check's verdict on one fix it was shown: `verdict` is verified, not_verified
    or not_seen (checked after parsing, like a fix's kind)."""

    fix_id: int
    verdict: str
    reason: str


class CheckReport(BaseModel):
    findings: list[ReportedFinding]
    # Only when the check was shown fixes awaiting a verdict; optional like a finding's fix.
    verdicts: list[ReportedVerdict] | None = None


@dataclass(frozen=True)
class InvestigationAgentFactory:
    """Builds the agent for one check. It carries the saved provider settings, so
    `investigate` always knows the key to scrub from error text (`secret`), and the options
    and prompts read when the run started (`checks.*` and `tools.*`), which the whole run
    uses."""

    config: AiConfig = field(repr=False)  # holds the API key
    settings: Settings
    docker: DockerHost
    started_at: datetime
    host: dict | None
    make_agent: Callable[..., Agent] = default_make_agent
    repos: RepoAccess | None = None
    options: Options = field(default_factory=Options.defaults)
    prompts: Prompts = field(default_factory=Prompts.defaults)
    # The web while web search is on (else no web tools), and the GitHub token to keep
    # out of searches and links beside the API key.
    web: WebRun | None = None
    github_token: str | None = field(default=None, repr=False)
    # What the run records while trace export is on; None (evals, tests) traces nothing.
    tracing: Tracing | None = None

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
        history: str = "",
        fixes: str = "",
        approvable: str = "",
        host_tools: str = "",
        finding_id: int | None = None,
        awaiting: str = "",
    ) -> Agent:
        """With `finding`, the agent is asked for a fix to that finding instead of a check.
        `finding_id` (else `finding`'s id) is the finding the run is about: its tools leave it
        out of a container's history, so the agent never reports it as another finding."""
        about = finding.get("id") if finding is not None else finding_id
        checks = self.options.checks
        system = (
            build_proposal_prompt(
                self.host,
                self.prompts,
                finding,
                history=history,
                fixes=fixes,
                approvable=approvable,
                host_tools=host_tools,
                web=self.web is not None,
            )
            if finding is not None
            else build_investigation_prompt(
                self.host,
                self.prompts,
                focus_summary=focus_summary,
                open_subjects=open_subjects,
                history=history,
                fixes=fixes,
                approvable=approvable,
                host_tools=host_tools,
                awaiting=awaiting,
                web=self.web is not None,
            )
        )
        tools = build_tools(
            self.settings.db_path,
            self.docker,
            interval=capture_interval(self.options),
            started_at=self.started_at,
            host_mounted=self.settings.host_root is not None,
            repos=self.repos,
            options=self.options,
            secret=self.config.api_key,
            exclude_finding_id=about if isinstance(about, int) else None,
        )
        gate = make_gate((*TOOL_NAMES, RECALL_TOOL), checks.max_lookups, RUN_BUDGET_USED)
        if self.web is not None:
            web_gate = with_web_budget(
                gate,
                max_searches=self.options.web.max_searches,
                max_pages=self.options.web.max_pages,
                unattended=True,
            )
            # Nobody watches this run: it opens only the pages it found itself.
            tools += build_web_tools(
                self.web,
                unattended=True,
                secrets=(self.config.api_key or "", self.github_token or ""),
                options=self.options,
                refund=web_gate.refund,
            )
            gate = web_gate
        return build_agent(
            self.make_agent,
            config=self.config,
            system=system,
            tools=tools,
            on_tool_call=gate,
            max_iterations=checks.max_steps,
            max_tokens=checks.max_tokens,
            run_timeout=checks.time_limit.total_seconds(),
            db_path=db_path,
            session_ttl=None,
            context=self.options.context,
            # Both phases are one run: phase 2 must see phase 1's log lines to cite them.
            pointers=False,
            tracing=self.tracing,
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
    options: Options | None = None,
    prompts: Prompts | None = None,
    web: WebRun | None = None,
    github_token: str | None = None,
    tracing: Tracing | None = None,
) -> InvestigationAgentFactory:
    """The factory `investigate` calls once, with a throwaway database path and what the
    prompt needs to know about this check. `options` and `prompts` are read once when the
    run starts (the defaults when None)."""
    return InvestigationAgentFactory(
        config,
        settings,
        docker,
        started_at,
        host,
        make_agent,
        repos,
        options if options is not None else Options.defaults(),
        prompts if prompts is not None else Prompts.defaults(),
        web,
        github_token,
        tracing,
    )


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


def options_for(agent_factory: AgentFactory) -> Options:
    """The options a run uses: those its factory carries, else the defaults (a plain
    factory, as in tests)."""
    if isinstance(agent_factory, InvestigationAgentFactory):
        return agent_factory.options
    return Options.defaults()


def tracing_for(agent_factory: AgentFactory) -> Tracing | None:
    """What a run records: its factory's tracing while trace export is on, else None (a plain
    factory, as in tests and evals, never traces)."""
    if isinstance(agent_factory, InvestigationAgentFactory):
        return agent_factory.tracing
    return None


def settings_for(agent_factory: AgentFactory) -> Settings | None:
    if isinstance(agent_factory, InvestigationAgentFactory):
        return agent_factory.settings
    return None


def prompts_for(agent_factory: AgentFactory) -> Prompts:
    """The prompts a run uses: those its factory carries, else the defaults."""
    if isinstance(agent_factory, InvestigationAgentFactory):
        return agent_factory.prompts
    return Prompts.defaults()


def request_for(focus: Signal | None, prompts: Prompts) -> str:
    """The message that starts a check: the daily one, or an investigation of what a rule
    saw, with `{subject}` replaced (plain replacement: other braces are left alone)."""
    if focus is None:
        return prompts.check_request_daily
    return prompts.check_request_focus.replace(SUBJECT, focus.subject)


ANSWER_REQUEST = DEFAULT_PROMPTS["check_answer"]  # the default; the run uses its prompts


async def investigate(
    agent_factory: AgentFactory,
    *,
    focus: Signal | None,
    open_findings: list[dict],
    subjects: Collection[str],
    secret: str | None = _NOT_GIVEN,
    recorder: RunRecorder | None = None,
    history: str = "",
    fixes: str = "",
    approvable: str = "",
    host_tools: str = "",
    finding_id: int | None = None,
    awaiting: str = "",
    offered: Collection[int] = (),
    verdicts: list[CheckVerdict] | None = None,
) -> list[FindingDraft]:
    """Run one check and return its verified drafts (an empty list when nothing is wrong).

    `awaiting` is the section listing the fixes awaiting a verdict (a daily check), and
    `offered` their ids: the check's verdicts on those fixes, and only those, are cleaned and
    appended to `verdicts` when it is given.

    `finding_id` is the open finding an investigation looks into (its rule's finding), kept
    out of what the agent's tools show of the container's past.

    `subjects` are the names a finding may be about: the current containers and "host".
    `secret` is the API key, removed from any error text; it comes from the factory made by
    `investigation_agent_factory` and must be given explicitly with any other factory.
    `recorder`, when given, records the run's events and token use (its caller ends it).
    Raises InvestigationError, or TypeError when no key source was given.
    """
    secret = _secret_for(agent_factory, secret)
    prompts = prompts_for(agent_factory)
    open_subjects = sorted({str(f["subject"]) for f in open_findings if f.get("subject")})
    reads: dict[str, list[str]] = {}
    keep_logs = _log_reader(reads)

    output = await run_structured(
        agent_factory,
        request_for(focus, prompts),
        CheckReport,
        answer_request=prompts.check_answer,
        secret=secret,
        on_result=keep_logs,
        recorder=recorder,
        focus_summary=focus.summary if focus else None,
        open_subjects=open_subjects,
        history=history,
        fixes=fixes,
        approvable=approvable,
        host_tools=host_tools,
        # Only when there is one: a plain factory (as in tests) need not take it.
        **({"finding_id": finding_id} if finding_id is not None else {}),
        **({"awaiting": awaiting} if awaiting else {}),
    )
    if not isinstance(output, CheckReport):
        raise InvestigationError("error", "The check ended without an answer.")
    if verdicts is not None:
        verdicts.extend(_verdicts(output, offered))
    return _drafts(
        output,
        reads,
        focus=focus,
        subjects=subjects,
        max_findings=MAX_FINDINGS,
        min_line=MIN_EVIDENCE_LINE,
    )


async def run_structured(
    agent_factory: AgentFactory,
    request: str,
    output_type: type[BaseModel],
    *,
    answer_request: str,
    secret: str | None,
    on_result: Callable[[str, dict, str, str], None] | None = None,
    recorder: RunRecorder | None = None,
    **factory_kwargs: Any,
) -> BaseModel | None:
    """One run of a check-shaped agent that answers as `output_type`: its output, or None
    when it ended without one.

    Two phases in one conversation: `request` with no output shape, so the agent investigates
    with its tools, then `answer_request` asking for `output_type`. Tool calls in either phase
    pass the agent's one gate (`checks.max_lookups` for the whole run); `checks.max_steps` and
    logpose's own run timeout apply to each phase, and `checks.time_limit` also bounds both
    phases together.
    `on_result(tool name, arguments, text, call id)` sees each tool result that did not fail,
    in either phase. Errors become InvestigationError, with `secret` scrubbed from them.
    `recorder`, when given, sees every event of both phases (the first phase's final text as
    the agent's notes, the second's as its answer) and the error a run ends with; it is
    flushed after each phase. Its caller ends it."""
    try:
        return await _run_structured(
            agent_factory,
            request,
            output_type,
            answer_request=answer_request,
            secret=secret,
            on_result=on_result,
            recorder=recorder,
            **factory_kwargs,
        )
    except InvestigationError as exc:
        if recorder is not None:
            recorder.add("error", exc.message)
            await recorder.flush()
        raise


async def _run_structured(
    agent_factory: AgentFactory,
    request: str,
    output_type: type[BaseModel],
    *,
    answer_request: str,
    secret: str | None,
    on_result: Callable[[str, dict, str, str], None] | None,
    recorder: RunRecorder | None,
    **factory_kwargs: Any,
) -> BaseModel | None:
    output: BaseModel | None = None
    time_limit = options_for(agent_factory).checks.time_limit.total_seconds()
    tracing = tracing_for(agent_factory)
    kind = recorder.kind if recorder is not None else "check"
    run_id = recorder.run_id if recorder is not None else None
    phases = 0
    # logpose keeps no session here and, for a sessionless run, no run record either; it
    # still opens a database: keep that file in a directory that is deleted when the run
    # ends, or, while the run is traced, use traces.db, where the sender finds its spans.
    with run_database(tracing, settings_for(agent_factory), SCRATCH_PREFIX) as db_path:
        agent: Agent | None = None
        try:
            agent = built = agent_factory(db_path, **factory_kwargs)
            conversation = Conversation()  # in memory only: both phases share it

            async def phase(prompt: str, shape: type[BaseModel] | None) -> BaseModel | None:
                nonlocal phases
                phases += 1
                # Tool calls awaiting their results, per phase: a phase ends with none left
                # open, and a result must never be matched to the other phase's call.
                pending: list[tuple[str, str, dict]] = []
                result: BaseModel | None = None
                final = "notes" if shape is None else "answer"
                if recorder is not None:
                    recorder.add("request", prompt)
                stream = built.stream(
                    prompt,
                    conversation=conversation,
                    output_type=shape,
                    **run_labels(tracing, run_id, kind, phases),
                )
                async with aclosing(stream) as events:
                    async for event in events:
                        if recorder is not None:
                            recorder.observe(event, final_text=final)
                            # Saved as the run goes, so the page can show a check live.
                            if isinstance(event, (ToolResult, TurnEnd)):
                                await recorder.flush()
                        if isinstance(event, ToolCall):
                            args = event.input if isinstance(event.input, dict) else {}
                            pending.append((event.id, event.name, args))
                        elif isinstance(event, ToolResult):
                            call = _take(pending, event.id)
                            if call is None or event.is_error or not isinstance(event.content, str):
                                continue
                            if on_result is not None:
                                on_result(call[1], call[2], event.content, call[0])
                        elif isinstance(event, RunEnd):
                            result = event.result.output
                if recorder is not None:
                    await recorder.flush()
                return result

            async with asyncio.timeout(time_limit):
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
            config = (
                agent_factory.config
                if isinstance(agent_factory, InvestigationAgentFactory)
                else None
            )
            if refused(exc.status_code, getattr(config, "fields", None) or {}):
                model = str(getattr(config, "model", "") or "the model")
                raise InvestigationError(
                    "thinking_refused", REFUSED_TEXT.format(model=model, detail=detail)
                ) from None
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


def _log_reader(reads: dict[str, list[str]]) -> Callable[[str, dict, str, str], None]:
    """An `on_result` that keeps each `container_logs` result under its container's name, and
    a page of one read back with `recall_tool_output` too: what the agent recalls it has read.
    A recalled page keeps only its whole lines (one cut at its start or end is dropped)."""
    logs_calls: dict[str, str] = {}  # call id -> container name

    def keep(name: str, args: dict, content: str, call_id: str) -> None:
        if name == LOGS_TOOL:
            target = args.get("name")
            if isinstance(target, str):
                logs_calls[call_id] = target
                reads.setdefault(target, []).append(content)
        elif name == RECALL_TOOL:
            target = logs_calls.get(str(args.get("call_id")))
            if target is not None:
                reads.setdefault(target, []).append(_whole_page(content, args.get("offset")))

    return keep


def _whole_page(page: str, offset: Any) -> str:
    """The whole lines of one `recall_tool_output` page."""
    body = _RECALL_MORE.sub("", page)
    rows = body.split("\n")
    if body != page:
        rows = rows[:-1]  # more follows: the page ends inside a line
    if isinstance(offset, int) and offset > 0:
        rows = rows[1:]  # the page starts inside a line
    return "\n".join(rows)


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


def _index(texts: list[str], min_line: int) -> dict[str, tuple[str, str | None]]:
    """Every whole, timestamped log line in `texts`, findable with or without its timestamp,
    mapped to (the line without its timestamp, that time). A line shorter than `min_line`
    characters after its timestamp says too little to be evidence."""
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
            if len(message) < min_line:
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
    if fix.kind not in ("container", "host", "repository", "docker"):
        return None  # a kind we do not know drops the fix, not the report
    summary = _text(fix.summary, MAX_SUMMARY)
    prompt = _text(fix.prompt, MAX_PROMPT)
    if not summary or not prompt:
        return None
    if subject.strip() == HOST and fix.kind not in ("host", "docker"):
        return None  # a finding about the host can only get a host or Docker fix
    return FixDraft(cast(Kind, fix.kind), summary, prompt)


def _verdicts(report: CheckReport, offered: Collection[int]) -> list[CheckVerdict]:
    """The report's verdicts on the fixes it was shown: a known verdict, the first per fix,
    the reason one redacted line. Anything about another fix id is dropped."""
    out: list[CheckVerdict] = []
    seen: set[int] = set()
    for item in report.verdicts or ():
        verdict = item.verdict.strip().lower()
        if item.fix_id not in offered or item.fix_id in seen or verdict not in VERDICTS:
            continue
        seen.add(item.fix_id)
        reason = " ".join(redact(item.reason).split())[:MAX_VERDICT_REASON].strip()
        out.append(CheckVerdict(item.fix_id, verdict, reason))
    return out


def _drafts(
    report: CheckReport,
    reads: dict[str, list[str]],
    *,
    focus: Signal | None,
    subjects: Collection[str],
    max_findings: int,
    min_line: int,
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
        lines = _index(reads.get(subject, []), min_line) if subject != HOST else {}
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
        if len(drafts) == max_findings:
            break
    return drafts
