"""The one gate every tool call passes through."""

import threading
from collections.abc import Callable, Iterable
from typing import Any

NOT_AVAILABLE = "That tool isn't available."
# What a refused call says once a budget is used, one text per kind of run (2026-12-09).
BUDGET_USED = "You have used all the lookups allowed for one answer. Answer with what you have."
RUN_BUDGET_USED = "You have used all the lookups allowed for this run. Answer with what you have."
FIX_READS_USED = (
    "You have used {all} allowed for this fix. Carry on with what you have, and report what "
    "you did."
)
FIX_ACTS_USED = (
    "You have used {all} allowed for this fix. Stop, and report what you did and what is "
    "left to do."
)


def all_of(n: int, word: str, plural: str | None = None) -> str:
    """ "all 15 commands", or "the one command" when there is one. `plural` where adding
    an s won't do ("web searches")."""
    return f"the one {word}" if n == 1 else f"all {n} {plural or word + 's'}"


def fix_budget_texts(kind: str, max_reads: int, max_acts: int) -> tuple[str, str]:
    """What a fix's refused read and refused action say, naming the limit: commands for a
    host fix, actions for a container or Docker fix."""
    word = "command" if kind == "host" else "action"
    return (
        FIX_READS_USED.format(all=all_of(max_reads, "lookup")),
        FIX_ACTS_USED.format(all=all_of(max_acts, word)),
    )


def make_gate(
    allowed: Iterable[str], max_calls: int, used_text: str = BUDGET_USED
) -> Callable[[Any], str | None]:
    """A gate for logpose's `on_tool_call`, with its own counter, so make one per answer.

    It refuses any tool that is not on the allowed list and every call after the
    `max_calls`-th, with `used_text`. Returning None lets a call through; a string blocks it
    and is shown to the model as the tool's error.
    """
    names = frozenset(allowed)
    used = 0

    def gate(call: Any) -> str | None:
        nonlocal used
        if call.name not in names:
            return NOT_AVAILABLE
        used += 1
        if used > max_calls:
            return used_text
        return None

    return gate


class SplitGate:
    """A gate with two budgets: one for read tools, one for action tools.

    Like `make_gate`, make one per run. A tool on neither list is refused without using
    either budget; a read past `max_reads` or an action past `max_acts` is refused with
    `reads_text` or `acts_text`. An action call the tool itself then refuses without
    acting (busy, not allowed, refused by the decision point, turned into a request) is
    handed back with `refund_action`, from any thread: only an action that ran counts.
    `acts_used_up` says whether an action was refused because the budget was used.
    """

    def __init__(
        self,
        reads: Iterable[str],
        acts: Iterable[str],
        *,
        max_reads: int,
        max_acts: int,
        reads_text: str = BUDGET_USED,
        acts_text: str = BUDGET_USED,
    ) -> None:
        self._reads = frozenset(reads)
        self._acts = frozenset(acts)
        self._max_reads = max_reads
        self._max_acts = max_acts
        self._reads_text = reads_text
        self._acts_text = acts_text
        self._used_reads = 0
        self._used_acts = 0
        self.acts_used_up = False
        self._lock = threading.Lock()  # a refund comes from the action's worker thread

    def __call__(self, call: Any) -> str | None:
        with self._lock:
            if call.name in self._reads:
                self._used_reads += 1
                return self._reads_text if self._used_reads > self._max_reads else None
            if call.name in self._acts:
                if self._used_acts >= self._max_acts:
                    self.acts_used_up = True
                    return self._acts_text
                self._used_acts += 1
                return None
            return NOT_AVAILABLE

    def refund_action(self) -> None:
        """Give back one action call that did not act."""
        with self._lock:
            self._used_acts = max(0, self._used_acts - 1)

    @property
    def actions_used(self) -> int:
        return self._used_acts

    @property
    def max_actions(self) -> int:
        return self._max_acts


def make_split_gate(
    reads: Iterable[str],
    acts: Iterable[str],
    *,
    max_reads: int,
    max_acts: int,
    reads_text: str = BUDGET_USED,
    acts_text: str = BUDGET_USED,
) -> SplitGate:
    """A `SplitGate` (see there)."""
    return SplitGate(
        reads,
        acts,
        max_reads=max_reads,
        max_acts=max_acts,
        reads_text=reads_text,
        acts_text=acts_text,
    )


WEB_BUDGET_USED = "You have used {all} allowed for {where}. Answer with what you have."
WEB_NONE_ALLOWED = "No {words} are allowed for {where}. Answer with what you have."
_WEB_WORDS = {"web_search": ("web search", "web searches"), "read_page": ("web page", "web pages")}


class WebGate:
    """`gate` with the web tools counted apart, so web use never takes the lookups a run
    needs for the host: `web_search` past `max_searches` and `read_page` past `max_pages`
    are refused, saying which limit; every other call goes to `gate`. Make one per run.

    A web call the tool refuses before sending anything (a search or link the checks
    refuse, a page a check may not open) is handed back with `refund`, from any thread,
    like `SplitGate.refund_action`: only a call that went out counts."""

    def __init__(
        self,
        gate: Callable[[Any], str | None],
        *,
        max_searches: int,
        max_pages: int,
        unattended: bool,
    ) -> None:
        self._gate = gate
        self._where = "this run" if unattended else "one answer"
        self._limits = {"web_search": max_searches, "read_page": max_pages}
        self._used = dict.fromkeys(self._limits, 0)
        self._lock = threading.Lock()  # the tools of one turn run at once, in threads

    def __call__(self, call: Any) -> str | None:
        if call.name not in self._limits:
            return self._gate(call)
        one, many = _WEB_WORDS[call.name]
        limit = self._limits[call.name]
        with self._lock:
            if self._used[call.name] < limit:
                self._used[call.name] += 1
                return None
        if limit <= 0:
            return WEB_NONE_ALLOWED.format(words=many, where=self._where)
        return WEB_BUDGET_USED.format(all=all_of(limit, one, many), where=self._where)

    def refund(self, name: str) -> None:
        """Give back one `name` call (`web_search` or `read_page`) that sent nothing."""
        with self._lock:
            if name in self._used:
                self._used[name] = max(0, self._used[name] - 1)


def with_web_budget(
    gate: Callable[[Any], str | None], *, max_searches: int, max_pages: int, unattended: bool
) -> WebGate:
    """A `WebGate` (see there)."""
    return WebGate(gate, max_searches=max_searches, max_pages=max_pages, unattended=unattended)
