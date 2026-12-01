"""The one gate every tool call passes through."""

from collections.abc import Callable, Iterable
from typing import Any

NOT_AVAILABLE = "That tool isn't available."
BUDGET_USED = "You have used all the lookups allowed for one answer. Answer with what you have."


def make_gate(allowed: Iterable[str], max_calls: int) -> Callable[[Any], str | None]:
    """A gate for logpose's `on_tool_call`, with its own counter, so make one per answer.

    It refuses any tool that is not on the allowed list and every call after the
    `max_calls`-th. Returning None lets a call through; a string blocks it and is shown to
    the model as the tool's error.
    """
    names = frozenset(allowed)
    used = 0

    def gate(call: Any) -> str | None:
        nonlocal used
        if call.name not in names:
            return NOT_AVAILABLE
        used += 1
        if used > max_calls:
            return BUDGET_USED
        return None

    return gate


def make_split_gate(
    reads: Iterable[str], acts: Iterable[str], *, max_reads: int, max_acts: int
) -> Callable[[Any], str | None]:
    """A gate with two budgets: one for read tools, one for action tools.

    Like `make_gate`, make one per run. A tool on neither list is refused without using
    either budget; a read past `max_reads` or an action past `max_acts` is refused.
    """
    read_names = frozenset(reads)
    act_names = frozenset(acts)
    used_reads = 0
    used_acts = 0

    def gate(call: Any) -> str | None:
        nonlocal used_reads, used_acts
        if call.name in read_names:
            used_reads += 1
            return BUDGET_USED if used_reads > max_reads else None
        if call.name in act_names:
            used_acts += 1
            return BUDGET_USED if used_acts > max_acts else None
        return NOT_AVAILABLE

    return gate
