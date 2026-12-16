from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, StrictBool, StrictInt, StrictStr, field_validator

from vegapunk.ai import store
from vegapunk.api.queries import z
from vegapunk.api.security import AppHeader
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.fixes.store import clean_reason
from vegapunk.host.actions import is_helper, is_rollback_copy
from vegapunk.watch import findings
from vegapunk.watch.runner import CHECK_KEY

router = APIRouter(prefix="/api/findings")
settings_router = APIRouter(prefix="/api/settings")
Admin_ = Annotated[Admin, Depends(require_admin)]


NO_SUCH = "No such finding."
MAX_ID = 2**63 - 1

_ITEM_FIELDS = (
    "id key subject title status trigger first_seen_at last_seen_at reviewed_at resolved_at "
    "agent_state"
).split()


class ChecksIn(BaseModel):
    enabled: StrictBool
    hour: StrictInt
    watch_enabled: StrictBool
    minute: StrictInt = 0  # 0 or 30


class ReasonIn(BaseModel):
    """The optional body of a rejection (and of a review): one short line of the
    administrator's own words."""

    reason: StrictStr | None = None

    @field_validator("reason")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return clean_reason(value)  # a ValueError becomes a 422


HOST_LINK = "/hosts/local"


def subject_links(conn, subjects) -> dict[str, str | None]:
    """Where each subject's own page is: the host's, or a current container's (exact name, not
    removed, on this host), else None (a removed container, a rollback copy, anything else).
    One query for any number of subjects. For the screens only: the agent's tools and MCP
    don't read it."""
    names = sorted({s for s in subjects if s != "host"})
    current: set[str] = set()
    if names:
        marks = ",".join("?" * len(names))
        current = {
            r["name"]
            for r in conn.execute(
                f"SELECT DISTINCT name FROM containers WHERE removed_at IS NULL "
                f"AND host_id = ? AND name IN ({marks})",
                (LOCAL_HOST_ID, *names),
            )
        }
    out: dict[str, str | None] = {}
    for s in subjects:
        if s == "host":
            out[s] = HOST_LINK
        elif s in current and not is_rollback_copy(s) and not is_helper(s):
            out[s] = f"/containers/{s}"
        else:
            out[s] = None
    return out


def _finding_id(raw: str) -> int:
    if len(raw) > 19 or not raw.isascii() or not raw.isdigit() or not 0 < int(raw) <= MAX_ID:
        raise HTTPException(404, NO_SUCH)
    return int(raw)


def _check_has_run(conn) -> bool:
    """A fresh install stores a placeholder last run time before any check ran."""
    row = conn.execute(
        "SELECT 1 FROM investigations WHERE key = ? LIMIT 1", (CHECK_KEY,)
    ).fetchone()
    return row is not None


def _checks(conn, runner_status: dict | None) -> dict:
    state = findings.load_check_state(conn)
    ran = _check_has_run(conn)
    if runner_status is None:
        return {
            "enabled": state.enabled,
            "hour": state.hour,
            "minute": state.minute,
            "watch_enabled": state.watch_enabled,
            "last_run_at": z(state.last_run_at) if ran else None,
            "last_error": state.last_error,
            "skipped": None,
            "running": False,
        }
    running = bool(runner_status["running"])
    return {
        "enabled": state.enabled,
        "hour": state.hour,
        "minute": state.minute,
        "watch_enabled": state.watch_enabled,
        "last_run_at": runner_status["last_run_at"] if ran else None,
        # The runner marks a run as interrupted when it starts; hide that during a run.
        "last_error": None if running else runner_status["last_error"],
        "skipped": runner_status["skipped"],
        "running": running,
    }


@router.get("")
async def list_all(
    conn: Db,
    request: Request,
    _: Admin_,
    status: Literal["open", "resolved", "reviewed"] | None = None,
    q: str | None = None,
) -> dict:
    runner = request.app.state.runner
    runner_status = await runner.status() if runner is not None else None
    return await run_in_threadpool(_list, conn, status, q, runner_status)


def _list(conn, status: str | None, q: str | None, runner_status: dict | None) -> dict:
    rows = findings.list_findings(conn, status=status, query=q)
    linked = store.conversation_ids_by_finding(conn)
    links = subject_links(conn, {r["subject"] for r in rows})
    return {
        "items": [
            {
                **{k: r[k] for k in _ITEM_FIELDS},
                "conversation_id": linked.get(r["id"]),
                "subject_link": links.get(r["subject"]),
            }
            for r in rows
        ],
        "open_count": findings.open_count(conn),
        "checks": _checks(conn, runner_status),
    }


_CONFLICTS = {
    "off": "The agent is off. Connect an AI provider, or switch it on, in Settings.",
    "key_rejected": "Your AI provider rejected the API key.",
    "unsupported": "Your AI provider can't give structured answers, so checks can't run.",
}


@router.post("/check", status_code=202)
async def check_now(request: Request, _: Admin_, __: None = AppHeader) -> dict:
    runner = request.app.state.runner
    if runner is None:
        raise HTTPException(409, "Checks aren't running on this server.")
    status = await runner.status()
    if status["skipped"] in _CONFLICTS:
        raise HTTPException(409, _CONFLICTS[status["skipped"]])
    if status["running"] or not await runner.run_check_now():
        raise HTTPException(409, "Another check is running. Try again in a moment.")
    return {"started": True}


@router.get("/{finding_id}")
def get_one(finding_id: str, request: Request, conn: Db, _: Admin_) -> dict:
    from vegapunk.api.fixes import latest_payload  # it imports this module

    found = findings.get_finding(conn, _finding_id(finding_id))
    if found is None:
        raise HTTPException(404, NO_SUCH)
    conversation = store.conversation_for_finding(conn, found["id"])
    return {
        **found,
        "conversation_id": conversation["id"] if conversation else None,
        "subject_link": subject_links(conn, [found["subject"]])[found["subject"]],
        "fix": latest_payload(request, conn, found["id"]),
    }


@router.post("/{finding_id}/review", status_code=204)
def review_one(
    finding_id: str, conn: Db, _: Admin_, __: None = AppHeader, body: ReasonIn | None = None
) -> Response:
    fid = _finding_id(finding_id)
    if findings.get_finding(conn, fid) is None:
        raise HTTPException(404, NO_SUCH)
    findings.review(conn, fid, datetime.now(UTC), body.reason if body else None)
    return Response(status_code=204)


@settings_router.get("/checks")
def get_checks(conn: Db, _: Admin_) -> dict:
    return check_settings_payload(conn)


def check_settings_payload(conn) -> dict:
    s = findings.load_check_settings(conn)
    return {
        "enabled": s.enabled,
        "hour": s.hour,
        "minute": s.minute,
        "watch_enabled": s.watch_enabled,
    }


@settings_router.put("/checks")
def put_checks(body: ChecksIn, conn: Db, _: Admin_) -> dict:
    try:
        findings.save_check_settings(conn, body.enabled, body.hour, body.watch_enabled, body.minute)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return check_settings_payload(conn)
