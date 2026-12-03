"""Running scenarios: seed, investigate with the real code, score, repeat, aggregate.

Each run gets its own throwaway data directory under `scratch`. A rule trigger is turned into
a signal by the real rules on the seeded database; if they do not fire (a scenario whose
data falls short of a threshold), the signal is built from the trigger and the result says
so. The run is recorded in the throwaway database like any other, and the agent's notes and
answer are read back from that record.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from logpose import Agent, RunEnd

from vegapunk.ai.operator import Operator, default_make_agent
from vegapunk.db import connect
from vegapunk.evals.scenario import Scenario
from vegapunk.evals.score import Outcome, agent_texts, score
from vegapunk.evals.seed import Seeded, Source, seed
from vegapunk.options import capture_interval
from vegapunk.runs.recorder import RunRecorder, outcome_for
from vegapunk.runs.store import RunUsage
from vegapunk.watch import rules
from vegapunk.watch.findings import FindingDraft
from vegapunk.watch.investigate import (
    InvestigationError,
    investigate,
    investigation_agent_factory,
)
from vegapunk.watch.rules import Signal

log = logging.getLogger(__name__)
HOST = "host"


@dataclass
class Attempt:
    outcomes: list[Outcome]
    drafts: list[FindingDraft]
    usage: RunUsage
    seconds: float
    error: str | None = None
    signal: str | None = None  # the focus's summary, for a rule trigger
    signal_from: str | None = None  # "rules", or "trigger" when the rules did not fire

    @property
    def passed(self) -> bool:
        return all(o.passed for o in self.outcomes)


@dataclass
class ScenarioResult:
    scenario: Scenario
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.attempts) and all(a.passed for a in self.attempts)

    def passes(self, index: int) -> int:
        """How many attempts passed expectation number `index`."""
        return sum(1 for a in self.attempts if a.outcomes[index].passed)

    @property
    def usage(self) -> RunUsage:
        total = RunUsage()
        for a in self.attempts:
            total = total + a.usage
        return total


class FullTextRecorder(RunRecorder):
    """A run's recorder that also keeps each phase's final text whole. The record cuts
    stored text, so scoring reads what the agent wrote from here instead."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.written: list[str] = []

    def observe(self, event, *, final_text=None) -> None:
        if isinstance(event, RunEnd) and isinstance(event.result.text, str):
            self.written.append(event.result.text)
        super().observe(event, final_text=final_text)


def _subjects(conn) -> list[str]:
    rows = conn.execute("SELECT DISTINCT name FROM containers WHERE removed_at IS NULL")
    return sorted({r["name"] for r in rows} | {HOST})


def focus_for(scenario: Scenario, seeded: Seeded) -> tuple[Signal | None, str | None]:
    """The signal a rule trigger starts with, and where it came from."""
    trigger = scenario.trigger
    if trigger.kind == "daily":
        return None, None
    conn = connect(seeded.settings.db_path)
    try:
        fired = rules.evaluate(
            conn,
            seeded.now,
            capture_interval(seeded.options),
            seeded.started_at,
            seeded.options,
        )
    finally:
        conn.close()
    for signal in fired:
        if signal.rule == trigger.rule and signal.subject == trigger.subject:
            return signal, "rules"
    stub = Signal(f"{trigger.rule}:{trigger.subject}", trigger.rule, trigger.subject, "")  # type: ignore[arg-type]
    summary = trigger.summary or f"{rules.rule_title(stub)}."
    return Signal(stub.key, stub.rule, stub.subject, summary), "trigger"


async def run_once(
    scenario: Scenario,
    source: Source,
    data_dir: Path,
    *,
    make_agent: Callable[..., Agent] = default_make_agent,
    now: datetime | None = None,
) -> Attempt:
    """Seed `data_dir` (new) with the scenario, run the check once and score it."""
    began = time.monotonic()
    now = now or datetime.now(UTC).replace(microsecond=0)
    seeded = seed(scenario, data_dir, source, now)
    focus, signal_from = focus_for(scenario, seeded)
    conn = connect(seeded.settings.db_path)
    try:
        subjects = _subjects(conn)
        host = Operator._host_facts(conn)
    finally:
        conn.close()
    factory = investigation_agent_factory(
        config=source.config,
        settings=seeded.settings,
        docker=seeded.docker,
        started_at=seeded.started_at,
        host=host,
        make_agent=make_agent,
        options=seeded.options,
        prompts=source.prompts,
    )
    recorder = FullTextRecorder(
        seeded.settings.db_path,
        "investigation" if focus else "check",
        model=source.config.model,
        subject=focus.subject if focus else None,
        fields=source.config.fields,
    )
    drafts: list[FindingDraft] = []
    error = None
    async with recorder:
        try:
            drafts = await investigate(
                factory, focus=focus, open_findings=[], subjects=subjects, recorder=recorder
            )
        except InvestigationError as exc:
            recorder.set_outcome(outcome_for(exc.code), exc.message)
            error = exc.message
    outcomes = score(scenario.expect, drafts, agent_texts(drafts, recorder.written), error)
    return Attempt(
        outcomes,
        drafts,
        recorder.usage,
        time.monotonic() - began,
        error,
        focus.summary if focus else None,
        signal_from,
    )


async def run_scenarios(
    scenarios: list[Scenario],
    source: Source,
    scratch: Path,
    *,
    repeat: int = 1,
    make_agent: Callable[..., Agent] = default_make_agent,
    progress: Callable[[str], None] | None = None,
) -> list[ScenarioResult]:
    """Each scenario `repeat` times, one after another, each run in a fresh data directory
    under `scratch`."""
    results = []
    for scenario in scenarios:
        result = ScenarioResult(scenario)
        for n in range(1, repeat + 1):
            if progress is not None:
                progress(f"{scenario.name}: run {n} of {repeat}")
            attempt = await run_once(
                scenario, source, scratch / f"{scenario.name}-{n}", make_agent=make_agent
            )
            result.attempts.append(attempt)
        results.append(result)
    return results
