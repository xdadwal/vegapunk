"""The fix routes: a finding's fix, as the administrator edits, approves, rejects or stops it,
rolls an update back or discards the copy it kept, and asking the agent to propose one.

Approving runs every check first, in a fixed order, and the first that fails is the answer:
the same text `cannot_approve` shows beside the fix before anyone presses Approve.
"""

import contextlib
import json
import logging
import re
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, StrictStr

from vegapunk.ai.prompt import PROJECT_FOLDER, plain_folder
from vegapunk.ai.store import AiConfig
from vegapunk.api.findings import _CONFLICTS, NO_SUCH, ReasonIn, _finding_id
from vegapunk.api.security import AppHeader
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.db import connect
from vegapunk.fixes import permissions, store
from vegapunk.fixes.execute import (
    HOST_COMMAND_TIMEOUT,
    ROLLBACK_KEEP,
    ExecutorBusy,
    RequestConflict,
)
from vegapunk.fixes.verify import VERIFY_CHECKS, VERIFY_TOOL, VERIFY_WINDOW
from vegapunk.host.actions import DOCKER_STOP_TIMEOUT, KEPT_GONE, Outcome
from vegapunk.host.docker import DockerError
from vegapunk.host.shell import CommandRefused, check_command
from vegapunk.options import Options, app_options
from vegapunk.watch import findings
from vegapunk.watch.runner import _provider

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/fixes")
findings_router = APIRouter(prefix="/api/findings")
Admin_ = Annotated[Admin, Depends(require_admin)]

NO_SUCH_FIX = "No such fix."
MAX_ID = 2**63 - 1

DECIDED = "This fix has already been decided."
NOT_OPEN = "This finding is no longer open."
HOST_UNAVAILABLE = "Host fixes can't run here."
REPOSITORY_LATER = "Repository fixes come in a later version."
CHANGED = "The container has changed since this fix was proposed."
OWN_CONTAINER = "Vegapunk can't stop or restart its own container."
FIX_RUNNING = "Another fix is running."
NOT_RUNNING = "This fix isn't running."
HAS_FIX = "This finding already has a fix."
CHECK_BUSY = "Another check is running. Try again in a moment."
NO_RUNNER = "Checks aren't running on this server."
RACE_REPORT = "Another fix was running."
COULD_NOT_START = "The fix couldn't start."
NOT_WAITING = "This fix isn't waiting for a decision."
REQUEST_DECIDED = "This request has already been decided."
ACTION_RUNNING = "Another action is running."
NO_SUCH_REQUEST = "No such request."
NOTHING_PENDING = "No command is waiting for a decision."
NO_ROLLBACK = "This fix kept no copy to roll back to."
OBSERVE_ONLY = "Agent permission level is Observe only."
ALWAYS_ASK = "Stopping, updating and cleaning up always ask, at every agent permission level."
HOST_ASKS = (
    "Host fixes run commands on the host as the user Vegapunk runs as (as root only if that "
    "user is root); anything that needs root asks you again: you see every command, and "
    "confirm the list, before it runs. They always ask, at every agent permission level."
)
HOST_ROOT_ONLY = (
    "The user Vegapunk runs as has no account on the host, so the agent can't run commands "
    "itself: it asks, and you approve each command, which runs as root. Host fixes always "
    "ask, at every agent permission level."
)

_FIELDS = (
    "id finding_id finding_title kind target_id target_name summary prompt prompt_edited "
    "status report created_at decided_at started_at finished_at steps verification verified_at "
    "approved_by rollback_container reject_reason agent_outcome agent_reason verify_checks"
).split()


class PromptIn(BaseModel):
    prompt: StrictStr


class RunIn(BaseModel):
    # A `timeout` sent by an older page is ignored like any field not named here: the time
    # limit is fixed (ROOT_COMMAND_TIMEOUT as root, HOST_COMMAND_TIMEOUT as the user).
    command: StrictStr | None = None


class RunAllIn(BaseModel):
    # Request id -> the command the administrator typed, only for those they edited.
    commands: dict[str, StrictStr] = {}


def _fix_id(raw: str) -> int:
    if len(raw) > 19 or not raw.isascii() or not raw.isdigit() or not 0 < int(raw) <= MAX_ID:
        raise HTTPException(404, NO_SUCH_FIX)
    return int(raw)


def approval(
    conn,
    fix: dict,
    *,
    own_id: str | None,
    crypto_key: bytes,
    busy: bool,
    host_reason: str | None = HOST_UNAVAILABLE,
) -> tuple[str | None, AiConfig | None]:
    """Why `fix` cannot be approved now (None if it can), and the provider to run it with.
    `host_reason` is why host commands can't run (None: they can), as last probed."""
    if fix["status"] != "proposed":
        return DECIDED, None
    if permissions.load_level(conn) == "observe_only":
        return OBSERVE_ONLY, None
    finding = findings.get_finding(conn, fix["finding_id"]) if fix["finding_id"] else None
    if finding is None or finding["status"] != "open":
        return NOT_OPEN, None
    if fix["kind"] == "host":
        if host_reason is not None:
            return host_reason, None
    elif fix["kind"] not in ("container", "docker"):
        return REPOSITORY_LATER, None
    if fix["kind"] == "container":  # a Docker fix has no container to check
        if (
            fix["target_id"] is None
            or store.current_container_id(conn, fix["target_name"]) != fix["target_id"]
        ):
            return CHANGED, None
        if own_id is not None and fix["target_id"] == own_id:
            return OWN_CONTAINER, None
    provider = _provider(conn, crypto_key)
    if provider.skipped is not None or provider.config is None:
        return _CONFLICTS[provider.skipped or "off"], None
    if busy or store.running_id(conn) is not None:
        return FIX_RUNNING, None
    return None, provider.config


def fix_payload(
    conn,
    fix: dict,
    *,
    own_id: str | None,
    crypto_key: bytes,
    busy: bool,
    options: Options | None = None,
    host_reason: str | None = HOST_UNAVAILABLE,
    folder: str | None = None,
    root_only: str | None = None,
    batch_running: bool = False,
) -> dict:
    """The fix as the API shows it, with whether it can be approved now and, for a proposed
    fix that cannot, why not. Never probes the host: `host_reason` is the cached answer.
    `batch_running`: Run all is at work on this fix's requests."""
    problem, _ = approval(
        conn, fix, own_id=own_id, crypto_key=crypto_key, busy=busy, host_reason=host_reason
    )
    keep = (options or Options.defaults()).fixes
    return {
        "verify_minutes": int(VERIFY_WINDOW.total_seconds() // 60),
        "verify_max_checks": VERIFY_CHECKS,
        "verify_note": _verify_note(fix),
        "rollback_keep_hours": int(ROLLBACK_KEEP.total_seconds() // 3600),
        "requests": _requests_view(fix, folder),
        "command_limit_seconds": HOST_COMMAND_TIMEOUT,
        "batch_running": batch_running,
        "max_actions": keep.max_actions,
        **{k: fix[k] for k in _FIELDS},
        "can_approve": problem is None,
        "cannot_approve": problem if fix["status"] == "proposed" else None,
        "approval_reason": approval_reason(conn, fix, root_only=root_only),
        "repeats": store.repeats(conn, fix) if fix["status"] == "proposed" else None,
        "can_rollback": _kept_problem(fix, busy, rollback=True) is None,
        "can_discard_rollback": _kept_problem(fix, busy, rollback=False) is None,
    }


def _verify_note(fix: dict) -> str | None:
    """What the newest verification step said (a daily check's verdict and its reason, or
    the signal's), or None before there is one."""
    notes = [s["output"] for s in fix.get("steps", ()) if s["tool"] == VERIFY_TOOL]
    return notes[-1] if notes else None


_EXIT = re.compile(r"Exit code (\d+)\.")


def _failure(step: dict | None) -> tuple[str, int | None] | None:
    """How a request's command failed, from the start of its step's output (as history
    reads it): ("exit", code), ("refused"|"stopped"|"interrupted"|"failed", None); None when
    it exited 0. A ran request with no step (it couldn't be saved) is "failed"."""
    if step is not None and step["ok"]:
        return None
    text = str(step["output"] or "") if step is not None else ""
    if match := _EXIT.match(text):
        return "exit", int(match.group(1))
    for word in ("refused", "stopped", "interrupted"):
        if text.startswith(word.capitalize()):
            return word, None
    return "failed", None


def _requests_view(fix: dict, folder: str | None) -> list[dict]:
    """A fix's requests in the order the agent asked them, each with its `position` and the
    `total`. Only the first pending one can run (any pending one may be skipped, out of
    turn): the later ones carry `waits_for` (the position of the first one not decided yet),
    and the next one `after_failure` when the request just before it ran and didn't exit 0."""
    reqs = fix["requests"]
    steps = {s["position"]: s for s in fix.get("steps") or ()}
    first_open = next((i for i, r in enumerate(reqs) if r["state"] in ("pending", "running")), None)
    out = []
    for i, r in enumerate(reqs):
        view = _request_view(r, folder)
        view["position"] = i + 1
        view["total"] = len(reqs)
        view["waits_for"] = None
        view["after_failure"] = None
        if r["state"] == "pending" and first_open is not None and first_open < i:
            view["waits_for"] = first_open + 1
        elif r["state"] == "pending" and i > 0 and reqs[i - 1]["state"] == "ran":
            failed = _failure(steps.get(reqs[i - 1]["step_position"]))
            if failed is not None:
                view["after_failure"] = {
                    "position": i,
                    "outcome": failed[0],
                    "exit_code": failed[1],
                }
        out.append(view)
    return out


def _request_view(r: dict, folder: str | None = None) -> dict:
    """A command request as shown: the exact stored command, never redacted or cut, so what
    the administrator sees is what Run runs. Redaction is for what reaches the AI provider;
    a request's command reaches only the administrator (steps keep a redacted input)."""
    decided = r["decided_command"]
    return {
        "id": r["id"],
        "skipped_by": r.get("skipped_by"),
        "command": r["command"],
        "decided_command": decided,
        "edited": decided is not None and decided != r["command"],
        "reason": r["reason"],
        "as_root": r["as_root"],
        "source": r["source"],
        "state": r["state"],
        "created_at": r["created_at"],
        "decided_at": r["decided_at"],
        "timeout": r["timeout"],
        "step_position": r["step_position"],
        # Where the command will start (what Run uses): a plain path, else a phrase; None
        # when unknown. A container's label is data, so it is never passed on as it is.
        "folder": None if folder is None else plain_folder(folder) or PROJECT_FOLDER,
    }


def approval_reason(conn, fix: dict, *, root_only: str | None = None) -> str:
    """The reason line of the approval card: the level that applies, or that this kind of
    action always asks (`root_only`: host commands run only as approved root requests)."""
    if fix["kind"] == "host":
        return HOST_ROOT_ONLY if root_only else HOST_ASKS
    if not permissions.start_restart_only(fix):
        return ALWAYS_ASK
    return f"Agent permission level is {permissions.LABELS[permissions.load_level(conn)]}."


async def auto_approve(app, fix_id: int) -> bool:
    """Approve and start a just-proposed fix on Auto-fix's word: only at the Auto-fix level,
    only a container fix that reads as starting or restarting, and only when it could be
    approved by hand right now. Its tool then refuses anything but start and restart. False
    when it was left for the administrator."""
    executor = app.state.executor
    crypto_key = app.state.crypto_key
    own_id = await executor.refresh_own_id()
    await executor.wait_for_action()
    busy = executor.busy()

    def decide() -> AiConfig | None:
        conn = connect(app.state.settings.db_path)
        try:
            fix = store.get(conn, fix_id)
            if fix is None or permissions.load_level(conn) != "auto_fix":
                return None
            if not permissions.start_restart_only(fix):
                return None
            problem, config = approval(conn, fix, own_id=own_id, crypto_key=crypto_key, busy=busy)
            if problem is not None:
                return None
            if not store.decide(
                conn, fix_id, "approved", datetime.now(UTC), approved_by="auto-fix"
            ):
                return None
            return config
        finally:
            conn.close()

    config = await run_in_threadpool(decide)
    if config is None:
        return False
    try:
        try:
            await executor.start(fix_id, config)
        except ExecutorBusy:
            if executor.running():
                raise
            await executor.wait_for_action()  # a probe took the lock between the check and now
            await executor.start(fix_id, config)
    except Exception as exc:
        # Never left approved with nothing running. By type only.
        log.error("An Auto-fix fix could not start: %s", type(exc).__name__)

        def fail() -> None:
            conn = connect(app.state.settings.db_path)
            try:
                store.finish(conn, fix_id, "failed", COULD_NOT_START, datetime.now(UTC))
            finally:
                conn.close()

        with contextlib.suppress(Exception):
            await run_in_threadpool(fail)
        return False
    return True


def _kept_problem(fix: dict, busy: bool, *, rollback: bool) -> str | None:
    """Why the copy an update kept can't be rolled back to (or discarded) now; None if it can.
    A kept copy without the new container's id (an update cut off after it renamed the
    original) can still be rolled back: the rollback puts it back only when nothing else
    has the name."""
    if fix["kind"] != "container" or not fix["rollback_container"]:
        return NO_ROLLBACK
    if busy or fix["status"] in store.LIVE:
        return FIX_RUNNING
    return None


def latest_payload(request: Request, conn, finding_id: int) -> dict | None:
    """The finding's newest fix, for the finding's own route (called off the event loop)."""
    fix = store.latest_for(conn, finding_id)
    return None if fix is None else _payload(request, conn, fix)


def _payload(request: Request, conn, fix: dict) -> dict:
    executor = request.app.state.executor
    # Read from Docker only while a request can still run (the Fix panel polls this).
    deciding = fix["status"] == "waiting" and any(
        r["state"] in ("pending", "running") for r in fix.get("requests") or ()
    )
    folder = executor.fix_folder(conn, fix["id"]) if deciding else None
    return fix_payload(
        conn,
        fix,
        own_id=executor.own_id,
        crypto_key=request.app.state.crypto_key,
        busy=executor.busy(),
        options=app_options(request.app),
        host_reason=executor.host_reason,
        folder=folder,
        root_only=getattr(executor, "root_only", None),
        batch_running=bool(getattr(executor, "batch_running", lambda _: False)(fix["id"])),
    )


def _get(conn, fix_id: int) -> dict:
    fix = store.get(conn, fix_id)
    if fix is None:
        raise HTTPException(404, NO_SUCH_FIX)
    return fix


@router.put("/{fix_id}")
def edit(fix_id: str, body: PromptIn, request: Request, conn: Db, _: Admin_) -> dict:
    fid = _fix_id(fix_id)
    prompt = body.prompt.strip()
    if not 0 < len(prompt) <= store.MAX_PROMPT:
        raise HTTPException(422, f"The prompt must be 1 to {store.MAX_PROMPT} characters.")
    _get(conn, fid)
    if not store.edit_prompt(conn, fid, prompt):
        raise HTTPException(409, DECIDED)
    return _payload(request, conn, _get(conn, fid))


@router.post("/{fix_id}/approve", status_code=202)
async def approve(fix_id: str, request: Request, conn: Db, _: Admin_, __: None = AppHeader) -> dict:
    fid = _fix_id(fix_id)
    executor = request.app.state.executor
    crypto_key = request.app.state.crypto_key
    # Read again (off the loop) when it was unknown at startup; still unknown, it warns once.
    own_id = await executor.refresh_own_id()
    # Probed again (in a thread, at most once a minute) only while it says host commands can't.
    host_reason = await executor.check_host()
    # The host probe (or a rollback) may hold the action lock: wait for it, then read busy
    # right before deciding, so a short action never fails an approval.
    await executor.wait_for_action()
    busy = executor.busy()

    def decide() -> AiConfig:
        fix = _get(conn, fid)
        problem, config = approval(
            conn,
            fix,
            own_id=own_id,
            crypto_key=crypto_key,
            busy=busy,
            host_reason=host_reason,
        )
        if problem is not None:
            raise HTTPException(409, problem)
        if not store.decide(conn, fid, "approved", datetime.now(UTC), approved_by="you"):
            raise HTTPException(409, DECIDED)
        return config

    config = await run_in_threadpool(decide)
    try:
        try:
            await executor.start(fid, config)
        except ExecutorBusy:
            if executor.running():
                raise
            await executor.wait_for_action()  # a probe took the lock between the check and now
            await executor.start(fid, config)
    except ExecutorBusy:
        # Another fix started between the check and now: this one never runs.
        await run_in_threadpool(store.finish, conn, fid, "failed", RACE_REPORT, datetime.now(UTC))
        raise HTTPException(409, FIX_RUNNING) from None
    except Exception as exc:
        # Never left approved with nothing running: that would hold the finding's one live fix
        # until a restart. By type only: the message may hold container text.
        log.error("A fix could not start: %s", type(exc).__name__)
        with contextlib.suppress(Exception):
            await run_in_threadpool(
                store.finish, conn, fid, "failed", COULD_NOT_START, datetime.now(UTC)
            )
        raise HTTPException(500, COULD_NOT_START) from None
    except BaseException:
        # Cancelled (the client left, or shutdown): record it here, without awaiting again.
        with contextlib.suppress(Exception):
            store.finish(conn, fid, "failed", COULD_NOT_START, datetime.now(UTC))
        raise
    return {"started": True}


@router.post("/{fix_id}/reject", status_code=204)
def reject(
    fix_id: str, conn: Db, _: Admin_, __: None = AppHeader, body: ReasonIn | None = None
) -> Response:
    fid = _fix_id(fix_id)
    _get(conn, fid)
    reason = body.reason if body else None
    if not store.decide(conn, fid, "rejected", datetime.now(UTC), reason=reason):
        raise HTTPException(409, DECIDED)
    return Response(status_code=204)


@router.post("/{fix_id}/stop", status_code=204)
async def stop(
    fix_id: str, request: Request, conn: Db, _: Admin_, __: None = AppHeader
) -> Response:
    fid = _fix_id(fix_id)
    await run_in_threadpool(_get, conn, fid)
    if not await request.app.state.executor.stop(fid):
        raise HTTPException(409, NOT_RUNNING)
    return Response(status_code=204)


async def _kept_action(request: Request, conn, fid: int, *, rollback: bool) -> dict:
    """Roll an update back, or discard the copy it kept: an action the administrator asked
    for, run off the event loop and recorded as a step of the fix."""
    executor = request.app.state.executor
    actions = request.app.state.actions
    own_id = await executor.refresh_own_id()
    stop_timeout = DOCKER_STOP_TIMEOUT

    def act() -> tuple[bool, str]:
        fix = _get(conn, fid)  # read again under the lock: a fix may have ended or started
        problem = _kept_problem(fix, executor.running(), rollback=rollback)
        if problem is not None:
            raise HTTPException(409, problem)
        kept = fix["rollback_container"]
        try:
            if rollback:
                out = actions.rollback(
                    fix["target_name"],
                    kept,
                    fix["new_container_id"],
                    stop_timeout=stop_timeout,
                    own_id=own_id,
                    restart_policy=fix["rollback_policy"],
                )
            else:
                out = actions.discard_rollback(kept, stop_timeout=stop_timeout, own_id=own_id)
        except DockerError as exc:
            out = Outcome(str(exc), ok=False)
        except ValueError:
            raise HTTPException(409, NO_ROLLBACK) from None
        ok = bool(getattr(out, "ok", False))
        now = datetime.now(UTC)
        store.add_step(
            conn,
            fid,
            tool="rollback" if rollback else "discard_rollback",
            input=json.dumps({"container": kept}, separators=(",", ":")),
            output=str(out),
            ok=ok,
            now=now,
            running_only=False,
        )
        # Gone (rolled back, discarded, or already removed): nothing is kept any more.
        if ok or out == KEPT_GONE:
            store.set_rollback_container(conn, fid, None)
        if ok and rollback:
            store.settle_pending(conn, fid, "not_verified", now)
        return ok, str(out)

    def held() -> dict:
        problem = _kept_problem(_get(conn, fid), executor.busy(), rollback=rollback)
        if problem is not None:
            raise HTTPException(409, problem)
        try:
            # The executor's one action lock: no fix starts or acts while this runs, and
            # `busy()` says so to anyone who asks.
            with executor.hold_action():
                ok, message = act()
        except ExecutorBusy:
            raise HTTPException(409, FIX_RUNNING) from None
        return {"ok": ok, "message": message, "fix": _payload(request, conn, _get(conn, fid))}

    return await run_in_threadpool(held)


@router.post("/{fix_id}/rollback")
async def rollback(
    fix_id: str, request: Request, conn: Db, _: Admin_, __: None = AppHeader
) -> dict:
    return await _kept_action(request, conn, _fix_id(fix_id), rollback=True)


@router.post("/{fix_id}/discard-rollback")
async def discard_rollback(
    fix_id: str, request: Request, conn: Db, _: Admin_, __: None = AppHeader
) -> dict:
    return await _kept_action(request, conn, _fix_id(fix_id), rollback=False)


@findings_router.post("/{finding_id}/fix", status_code=202)
async def propose(
    finding_id: str, request: Request, conn: Db, _: Admin_, __: None = AppHeader
) -> dict:
    fid = _finding_id(finding_id)
    crypto_key = request.app.state.crypto_key

    def check() -> None:
        found = findings.get_finding(conn, fid)
        if found is None:
            raise HTTPException(404, NO_SUCH)
        if found["status"] != "open":
            raise HTTPException(409, NOT_OPEN)
        live = store.latest_for(conn, fid)
        if live is not None and live["status"] in store.LIVE:
            raise HTTPException(409, HAS_FIX)
        skipped = _provider(conn, crypto_key).skipped
        if skipped is not None:
            raise HTTPException(409, _CONFLICTS[skipped])

    await run_in_threadpool(check)
    runner = request.app.state.runner
    if runner is None:
        raise HTTPException(409, NO_RUNNER)
    status = await runner.status()
    if status["skipped"] in _CONFLICTS:
        raise HTTPException(409, _CONFLICTS[status["skipped"]])
    if status["running"] or not await runner.propose_fix_now(fid):
        raise HTTPException(409, CHECK_BUSY)
    return {"started": True}


def _open_request(conn, fid: int, rid: str) -> dict:
    """The pending request `rid` of a waiting fix, else the error that says why not."""
    if len(rid) > 19 or not rid.isascii() or not rid.isdigit() or not 0 < int(rid) <= MAX_ID:
        raise HTTPException(404, NO_SUCH_REQUEST)
    fix = _get(conn, fid)
    request = next((r for r in fix["requests"] if r["id"] == int(rid)), None)
    if request is None:
        raise HTTPException(404, NO_SUCH_REQUEST)
    if fix["status"] != "waiting":
        raise HTTPException(409, NOT_WAITING)
    if request["state"] != "pending":
        raise HTTPException(409, REQUEST_DECIDED)
    return request


def _check_edit(command: str) -> None:
    try:
        check_command(command)
    except CommandRefused as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/{fix_id}/requests/{request_id}/run")
async def run_request(
    fix_id: str,
    request_id: str,
    request: Request,
    conn: Db,
    _: Admin_,
    __: None = AppHeader,
    body: RunIn | None = None,
) -> dict:
    """Run a command request as the administrator approved it: as written or edited. Only
    the next one in the agent's order runs."""
    fid = _fix_id(fix_id)
    executor = request.app.state.executor
    body = body or RunIn()

    def check() -> tuple[str | None, int]:
        req = _open_request(conn, fid, request_id)
        if (ahead := store.blocker(conn, req["id"])) is not None:
            raise HTTPException(409, store.out_of_turn(*ahead))
        if body.command is not None:
            _check_edit(body.command)
        if permissions.load_level(conn) == "observe_only":
            raise HTTPException(403, OBSERVE_ONLY)
        return body.command, req["id"]

    command, rid = await run_in_threadpool(check)
    if executor.busy():
        raise HTTPException(409, ACTION_RUNNING)
    try:
        await executor.run_request(fid, rid, command)
    except ExecutorBusy:
        raise HTTPException(409, ACTION_RUNNING) from None
    except RequestConflict as exc:
        raise HTTPException(409, str(exc)) from None
    return await run_in_threadpool(lambda: _payload(request, conn, _get(conn, fid)))


@router.post("/{fix_id}/requests/run-all", status_code=202)
async def run_all(
    fix_id: str,
    request: Request,
    conn: Db,
    _: Admin_,
    __: None = AppHeader,
    body: RunAllIn | None = None,
) -> dict:
    """Run every pending request of a waiting fix, in the agent's order, in the background:
    `commands` holds the ones the administrator edited, which run exactly as typed. The batch
    stops at the first command that fails, leaving the rest pending; Stop on the fix ends
    it. Answers at once with the fix, `batch_running` true."""
    fid = _fix_id(fix_id)
    executor = request.app.state.executor
    body = body or RunAllIn()

    def check() -> dict[int, str]:
        fix = _get(conn, fid)
        if fix["status"] != "waiting":
            raise HTTPException(409, NOT_WAITING)
        pending = {r["id"] for r in fix["requests"] if r["state"] == "pending"}
        if not pending:
            raise HTTPException(409, NOTHING_PENDING)
        if executor.busy():
            raise HTTPException(409, ACTION_RUNNING)
        edits: dict[int, str] = {}
        for raw, command in body.commands.items():
            if not (raw.isascii() and raw.isdigit() and len(raw) <= 19 and int(raw) in pending):
                raise HTTPException(422, "Only a command still waiting can be edited.")
            _check_edit(command)
            edits[int(raw)] = command
        if permissions.load_level(conn) == "observe_only":
            raise HTTPException(403, OBSERVE_ONLY)
        return edits

    edits = await run_in_threadpool(check)
    try:
        await executor.run_all(fid, edits)
    except ExecutorBusy:
        raise HTTPException(409, ACTION_RUNNING) from None
    except RequestConflict as exc:
        raise HTTPException(409, str(exc)) from None
    return await run_in_threadpool(lambda: _payload(request, conn, _get(conn, fid)))


@router.post("/{fix_id}/requests/{request_id}/skip")
async def skip_request(
    fix_id: str, request_id: str, request: Request, conn: Db, _: Admin_, __: None = AppHeader
) -> dict:
    """Skip a command request: nothing runs, and the fix settles when none are left."""
    fid = _fix_id(fix_id)
    executor = request.app.state.executor

    def skip() -> bool:
        req = _open_request(conn, fid, request_id)
        if (
            store.claim_request(
                conn, req["id"], state="skipped", command=None, timeout=None, now=datetime.now(UTC)
            )
            is None
        ):
            raise HTTPException(409, REQUEST_DECIDED)
        return store.pending_count(conn, fid) == 0

    if await run_in_threadpool(skip):
        await executor.settle(fid)
    return await run_in_threadpool(lambda: _payload(request, conn, _get(conn, fid)))


@router.post("/{fix_id}/requests/skip-rest")
async def skip_rest(
    fix_id: str, request: Request, conn: Db, _: Admin_, __: None = AppHeader
) -> dict:
    """Skip every pending request of a waiting fix: nothing runs, and the fix settles (a
    command already running settles it when it ends)."""
    fid = _fix_id(fix_id)
    executor = request.app.state.executor

    def skip() -> None:
        fix = _get(conn, fid)
        if fix["status"] != "waiting":
            raise HTTPException(409, NOT_WAITING)
        if store.skip_rest(conn, fid, datetime.now(UTC)) == 0:
            raise HTTPException(409, NOTHING_PENDING)

    await run_in_threadpool(skip)
    await executor.settle(fid)
    return await run_in_threadpool(lambda: _payload(request, conn, _get(conn, fid)))
