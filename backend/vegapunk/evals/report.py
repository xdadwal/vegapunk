"""Eval results: a table for the terminal and a JSON file to keep and compare."""

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from vegapunk.evals.run import ScenarioResult
from vegapunk.evals.seed import Source
from vegapunk.runs.store import RunUsage


def _tokens(usage: RunUsage) -> str:
    return f"{usage.input_tokens:,} in / {usage.output_tokens:,} out tokens"


def print_table(results: list[ScenarioResult], out: TextIO) -> None:
    for result in results:
        runs = len(result.attempts)
        verdict = "PASS" if result.passed else "FAIL"
        print(
            f"{result.scenario.name:<20} {verdict}  ({runs} run{'' if runs == 1 else 's'}, "
            f"{_tokens(result.usage)})",
            file=out,
        )
        for n, attempt in enumerate(result.attempts, 1):
            if attempt.error:
                print(f"    run {n} failed: {attempt.error}", file=out)
            elif attempt.signal_from == "trigger":
                print(
                    f"    run {n}: the rules did not fire; the trigger's signal was used", file=out
                )
        for i, e in enumerate(result.scenario.expect):
            passes = result.passes(i)
            mark = "ok  " if passes == runs else "FAIL"
            line = f"  {mark} {passes}/{runs}  {e.describe()}"
            failed = [
                (n, a.outcomes[i])
                for n, a in enumerate(result.attempts, 1)
                if not a.outcomes[i].passed
            ]
            if failed:
                n, outcome = failed[0]
                line += f" (run {n}: {outcome.reason})"
            print(line, file=out)
    passed = sum(1 for r in results if r.passed)
    print(f"\n{passed} of {len(results)} scenarios passed.", file=out)


def to_json(
    results: list[ScenarioResult],
    source: Source,
    *,
    repeat: int,
    started_at: datetime,
    finished_at: datetime,
) -> dict:
    """Everything a later comparison needs. The API key is never in it."""
    return {
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "model": source.config.model,
        "base_url": source.config.base_url,
        "repeat": repeat,
        "passed": all(r.passed for r in results),
        "scenarios": [
            {
                "name": r.scenario.name,
                "passed": r.passed,
                "usage": asdict(r.usage),
                "expectations": [
                    {
                        "description": e.describe(),
                        "type": e.type,
                        "passes": r.passes(i),
                        "runs": len(r.attempts),
                    }
                    for i, e in enumerate(r.scenario.expect)
                ],
                "attempts": [
                    {
                        "passed": a.passed,
                        "error": a.error,
                        "signal": a.signal,
                        "signal_from": a.signal_from,
                        "seconds": round(a.seconds, 2),
                        "usage": asdict(a.usage),
                        "results": [
                            {
                                "description": o.expectation.describe(),
                                "passed": o.passed,
                                "reason": o.reason,
                            }
                            for o in a.outcomes
                        ],
                        "findings": [
                            {
                                "subject": d.subject,
                                "title": d.title,
                                "diagnosis": d.diagnosis,
                                "suggested_fix": d.suggested_fix,
                                "evidence": [x.text for x in d.evidence],
                                "fix": (
                                    {"kind": d.fix.kind, "summary": d.fix.summary}
                                    if d.fix is not None
                                    else None
                                ),
                            }
                            for d in a.drafts
                        ],
                    }
                    for a in r.attempts
                ],
            }
            for r in results
        ],
    }


def result_path(data_dir: Path, at: datetime) -> Path:
    """Where a result is kept by default: `<data dir>/evals/<UTC timestamp>.json`."""
    return Path(data_dir) / "evals" / f"{at.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"


def write_json(payload: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
