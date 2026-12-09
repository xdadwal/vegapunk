"""Agent runs: the list, one run with its events, and token use. Read-only."""

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from vegapunk.ai.operator import step_label, step_parts
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.runs import store

router = APIRouter(prefix="/api/agent-runs")
Admin_ = Annotated[Admin, Depends(require_admin)]

NO_SUCH = "No such run."
MAX_ID = 2**63 - 1
DEFAULT_LIMIT = 30
MAX_LIMIT = 100


def _run_id(raw: str) -> int:
    if len(raw) > 19 or not raw.isascii() or not raw.isdigit() or not 0 < int(raw) <= MAX_ID:
        raise HTTPException(404, NO_SUCH)
    return int(raw)


def prices_of(conn) -> tuple[float | None, float | None]:
    row = conn.execute("SELECT price_in, price_out FROM ai_settings WHERE id = 1").fetchone()
    return (row["price_in"], row["price_out"]) if row else (None, None)


def cost_of(
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
    prices: tuple[float | None, float | None],
) -> float | None:
    """Cached tokens count as input. None unless both prices are set."""
    price_in, price_out = prices
    if price_in is None or price_out is None:
        return None
    return round(
        (input_tokens + cached_tokens) * price_in / 1e6 + output_tokens * price_out / 1e6, 4
    )


def with_extras(conn, rows: list[dict]) -> list[dict]:
    prices = prices_of(conn)
    items = []
    for row in rows:
        counts = conn.execute(
            "SELECT count(*) AS n FROM agent_run_events WHERE run_id = ?", (row["id"],)
        ).fetchone()
        item = dict(row)
        item["event_count"] = counts["n"]
        item["cost"] = cost_of(
            row["input_tokens"] or 0, row["cached_tokens"] or 0, row["output_tokens"] or 0, prices
        )
        if row["kind"] == "check":
            item["findings_raised"] = _findings_raised(conn, row)
        items.append(item)
    return items


def _findings_raised(conn, row: dict) -> int | None:
    """A check does not record which findings it stored. Its findings are the scheduled ones
    seen between its start and its end (stored just before it ends); None while it runs."""
    if row["finished_at"] is None:
        return None
    found = conn.execute(
        "SELECT count(*) AS n FROM findings WHERE trigger = 'scheduled' "
        "AND last_seen_at >= ? AND last_seen_at <= ?",
        (row["started_at"], row["finished_at"]),
    ).fetchone()
    return found["n"]


@router.get("")
async def list_runs(
    conn: Db,
    _: Admin_,
    finding_id: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    fix_id: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    kind: Annotated[str | None, Query(max_length=20)] = None,
    conversation_id: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> dict:
    if kind is not None and kind not in store.KINDS:
        raise HTTPException(422, "Unknown kind.")

    def read() -> list[dict]:
        rows = store.list_runs(
            conn,
            finding_id=finding_id,
            kind=kind,
            limit=limit,
            fix_id=fix_id,
            conversation_id=conversation_id,
        )
        return with_extras(conn, rows)

    return {"runs": await run_in_threadpool(read)}


def _totals(conn, since: datetime, prices) -> dict:
    by_kind = store.usage_totals(conn, since)
    total = {"runs": 0, "input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
    for t in by_kind.values():
        for k in total:
            total[k] += t[k]
    return {
        "runs": total["runs"],
        "input_tokens": total["input_tokens"],
        "output_tokens": total["output_tokens"],
        "cost": cost_of(
            total["input_tokens"], total["cached_tokens"], total["output_tokens"], prices
        ),
    }


def usage_payload(conn) -> dict:
    """Runs and tokens today and over the last 7 days (days in UTC), with cost when both
    prices are set, and the week's by kind of run."""
    now = datetime.now(UTC)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = midnight - timedelta(days=6)
    prices = prices_of(conn)
    by_kind = store.usage_totals(conn, week_start)
    return {
        "days_in": "UTC",
        "today": _totals(conn, midnight, prices),
        "week": _totals(conn, week_start, prices),
        "by_kind": {
            kind: {
                "runs": t["runs"],
                "input_tokens": t["input_tokens"],
                "output_tokens": t["output_tokens"],
            }
            for kind, t in by_kind.items()
        },
    }


@router.get("/usage")
async def usage(conn: Db, _: Admin_) -> dict:
    return await run_in_threadpool(usage_payload, conn)


def _labelled(event: dict) -> dict:
    """A tool call with what it did in plain words, as the chat says it ("Read the details of
    `web`"), and as a subject and a short phrase, to group a run's steps by what they read.
    Its stored arguments may be cut short, so they are read only if they parse."""
    if event["kind"] != "tool_call":
        return event
    try:
        args = json.loads(event["text"] or "{}")
    except ValueError:
        args = {}
    subject, short = step_parts(event["name"], args)
    return {**event, "label": step_label(event["name"], args), "subject": subject, "short": short}


def run_payload(conn, run_id: int) -> dict | None:
    """One run as its page shows it: the row with its cost, and its events, each tool call
    labelled. None when there is no such run."""
    run = store.get_run(conn, run_id)
    if run is None:
        return None
    events = run.pop("events")
    item = with_extras(conn, [run])[0]
    item["events"] = [_labelled(e) for e in events]
    return item


@router.get("/{run_id}")
async def get_run(run_id: str, conn: Db, _: Admin_) -> dict:
    run = await run_in_threadpool(run_payload, conn, _run_id(run_id))
    if run is None:
        raise HTTPException(404, NO_SUCH)
    return run
