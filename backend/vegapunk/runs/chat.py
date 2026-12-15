"""One chat's details for the Agent page's side panel: the model its newest answer used, how
full the context is, and the token use and cost of its recorded answers. Read-only, from
`agent_runs` (kind `chat`), which keeps runs for `capture.run_keep`, so the totals cover the
answers still kept. Tokens and cost count only the answers started at or after the last reset
of the cost totals; everything else counts every answer."""

import sqlite3
from datetime import datetime

from vegapunk.runs.cost import Prices, cost_of
from vegapunk.timefmt import z


def _seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    try:
        return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    except ValueError:
        return None


def chat_details(
    conn: sqlite3.Connection,
    conversation_id: str,
    *,
    prices: Prices,
    budget: int,
    compact_at: float,
    keep_days: float,
) -> dict:
    """Totals over the chat's finished answers, and the newest one's model and context.
    `budget` (`context.budget`) is the most input one request may carry, and `compact_at`
    the share of it at which older turns are summarized."""
    rows = conn.execute(
        "SELECT model, thinking, effort, started_at, finished_at, outcome, input_tokens, "
        "output_tokens, cached_tokens, reasoning_tokens, context_tokens FROM agent_runs "
        "WHERE kind = 'chat' AND conversation_id = ? AND finished_at IS NOT NULL "
        "ORDER BY started_at DESC, id DESC",
        (conversation_id,),
    ).fetchall()
    reset = datetime.fromisoformat(prices.since) if prices.since else None
    counted = [r for r in rows if reset is None or datetime.fromisoformat(r["started_at"]) >= reset]
    tokens = {
        "input": sum((r["input_tokens"] or 0) for r in counted),
        "cached": sum((r["cached_tokens"] or 0) for r in counted),
        "output": sum((r["output_tokens"] or 0) for r in counted),
        "reasoning": sum((r["reasoning_tokens"] or 0) for r in counted),
    }
    cost = cost_of(tokens["input"], tokens["cached"], tokens["output"], prices) if rows else None
    timed = [
        (s, r["output_tokens"] or 0)
        for r in rows
        if r["outcome"] == "done" and (s := _seconds(r["started_at"], r["finished_at"])) is not None
    ]
    times = [s for s, _ in timed]
    # Tokens out per second of answering, over the answers that finished: the time includes
    # the agent's tool calls, so it is how fast answers come, not the model's raw speed.
    spent = sum(times)
    per_second = round(sum(out for _, out in timed) / spent, 1) if timed and spent > 0 else None
    newest = rows[0] if rows else None
    context = next((r["context_tokens"] for r in rows if r["context_tokens"]), None)
    return {
        "answers": len(rows),
        "failed": sum(1 for r in rows if r["outcome"] != "done"),
        "model": newest["model"] if newest else None,
        "thinking": newest["thinking"] if newest else None,
        "effort": newest["effort"] if newest else None,
        "tokens": tokens,
        "cost": cost,
        "priced": prices.priced,
        "currency": prices.currency,
        "since": z(prices.since),
        "context": {"used": context, "budget": budget, "compact_at": compact_at},
        "average_seconds": round(sum(times) / len(times), 1) if times else None,
        "tokens_per_second": per_second,
        "first_at": z(rows[-1]["started_at"]) if rows else None,
        "last_at": z(newest["finished_at"]) if newest else None,
        "keep_days": keep_days,
    }
