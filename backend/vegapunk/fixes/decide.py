"""The decision point: whether a command the agent wants to run may run, must be asked
about, or is refused. Today everything is allowed; a guardrail can replace `AllowAll`."""

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class Check:
    command: str
    as_root: bool
    cwd: str | None
    fix_id: int
    finding_id: int | None
    asked_by: Literal["agent", "admin"]


@dataclass(frozen=True)
class Verdict:
    decision: Literal["allow", "ask", "refuse"]
    reason: str = ""


class Decider(Protocol):
    def decide(self, check: Check) -> Verdict: ...


class AllowAll:
    def decide(self, check: Check) -> Verdict:
        return Verdict("allow")


def refused_text(reason: object) -> str:
    """What a refusal shows: "Refused: <reason>", or just "Refused." when it gave none."""
    why = " ".join(str(reason).split()) if reason else ""
    return f"Refused: {why}" if why else "Refused."
