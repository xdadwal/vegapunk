"""Proposing a fix for a finding that has none, when the administrator asks for one.

One short run of the investigation agent (the same read tools, limits, two phases and error
mapping), told about the finding as data and answering in a fixed shape. Its fix passes the
same drop rules as a fix reported by a check. Nothing here is stored: the runner stores the draft.
"""

from pydantic import BaseModel

from vegapunk.ai.prompts_store import DEFAULT_PROMPTS
from vegapunk.fixes.store import FixDraft
from vegapunk.runs.recorder import RunRecorder
from vegapunk.watch.investigate import (
    _NOT_GIVEN,
    AgentFactory,
    ReportedFix,
    _secret_for,
    fix_draft,
    prompts_for,
    run_structured,
)

# The defaults; a run uses the prompts its factory carries (`propose_request`, `propose_answer`).
REQUEST = DEFAULT_PROMPTS["propose_request"]
ANSWER_REQUEST = DEFAULT_PROMPTS["propose_answer"]


class Proposal(BaseModel):
    fix: ReportedFix | None


async def propose_fix(
    agent_factory: AgentFactory,
    finding: dict,
    *,
    secret: str | None = _NOT_GIVEN,
    recorder: RunRecorder | None = None,
    history: str = "",
    fixes: str = "",
    approvable: str = "",
    host_tools: str = "",
) -> FixDraft | None:
    """The fix the agent proposes for `finding`, or None when it proposes none (or one the
    drop rules refuse). Raises InvestigationError when the run fails. `recorder`, when given,
    records the run (its caller ends it). `history`, `fixes` and `approvable` are the rendered
    sections for the prompt (`ai/history.py`), empty when there is nothing; `host_tools` is
    the line about the host's tools (`ai/prompt.py` `host_line`)."""
    secret = _secret_for(agent_factory, secret)
    prompts = prompts_for(agent_factory)
    output = await run_structured(
        agent_factory,
        prompts.propose_request,
        Proposal,
        answer_request=prompts.propose_answer,
        secret=secret,
        recorder=recorder,
        finding=finding,
        history=history,
        fixes=fixes,
        approvable=approvable,
        host_tools=host_tools,
    )
    if not isinstance(output, Proposal):
        return None
    return fix_draft(str(finding.get("subject") or ""), output.fix)
