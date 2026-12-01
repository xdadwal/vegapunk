"""Proposing a fix for a finding that has none, when the administrator asks for one.

One short run of the investigation agent (the same read tools, limits, two phases and error
mapping), told about the finding as data and answering in a fixed shape. Its fix passes the
same drop rules as a fix reported by a check. Nothing here is stored: the runner stores the draft.
"""

from pydantic import BaseModel

from vegapunk.fixes.store import FixDraft
from vegapunk.watch.investigate import (
    _NOT_GIVEN,
    AgentFactory,
    ReportedFix,
    _secret_for,
    fix_draft,
    run_structured,
)

REQUEST = "Propose a fix for the finding described in your instructions now."
ANSWER_REQUEST = "Now give the fix in the required shape, or none if there is no concrete action."


class Proposal(BaseModel):
    fix: ReportedFix | None


async def propose_fix(
    agent_factory: AgentFactory, finding: dict, *, secret: str | None = _NOT_GIVEN
) -> FixDraft | None:
    """The fix the agent proposes for `finding`, or None when it proposes none (or one the
    drop rules refuse). Raises InvestigationError when the run fails."""
    secret = _secret_for(agent_factory, secret)
    output = await run_structured(
        agent_factory,
        REQUEST,
        Proposal,
        answer_request=ANSWER_REQUEST,
        secret=secret,
        finding=finding,
    )
    if not isinstance(output, Proposal):
        return None
    return fix_draft(str(finding.get("subject") or ""), output.fix)
