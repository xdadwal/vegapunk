"""The executor's action tools: one per kind of fix.

A container fix gets `container_action` (start, stop, restart or update the fix's own
container); a Docker fix gets `docker_cleanup` (remove dangling images or the build cache);
a host fix gets `host_command` (one shell command on the host as the configured user,
`host/shell.py`) and `request_root` (asks the administrator to run one as root).
The container id is closed over, so the model can choose an action but never a container.
Failures come back as a short sentence rather than an exception.

An action runs on a worker thread that nothing can stop once it has begun, so each is
guarded by the executor's `lock`: while one is still running (even one whose tool call
logpose has given up on), another is refused, and the executor counts as busy. An update's
result is handed to `on_outcome` from that thread, so the copy it kept for rollback is
recorded even if nobody is waiting for the tool any more.
"""

import logging
import re
import threading
from collections.abc import Callable
from typing import Literal

from logpose import ToolDef, tool

from vegapunk.ai.redact import REDACTED, limit_text, redact
from vegapunk.fixes.decide import AllowAll, Check, Decider, refused_text
from vegapunk.fixes.permissions import AUTO_ONLY, BUSY, NOT_AVAILABLE
from vegapunk.fixes.store import ROOT_TOOL  # noqa: F401  (re-exported for the executor)
from vegapunk.host.actions import SUCCESS_SENTENCES, UP_TO_DATE, ContainerActions, Outcome
from vegapunk.host.docker import DockerError
from vegapunk.host.shell import CommandRefused, HostShell, ShellResult, check_command

log = logging.getLogger(__name__)

CONTAINER_TOOLS = ("container_action",)
DOCKER_TOOLS = ("docker_cleanup",)
HOST_TOOLS = ("host_command", "request_root")
# The tools that act. `request_root` runs nothing, so it is not one of them (no action budget).
ACTION_TOOL_NAMES = CONTAINER_TOOLS + DOCKER_TOOLS + ("host_command",)
MAX_REASON = 200
# How long a command the administrator approved to run as root may take (seconds): fixed,
# there is no choice. One run as the user keeps the executor's HOST_COMMAND_TIMEOUT.
ROOT_COMMAND_TIMEOUT = 600
ASKED_ROOT = "Asked the administrator to run it as root."
ASKED_DECISION = "That command was sent to the administrator, who has to approve it first."
MAX_OUTPUT = 2_000
# Seconds an update (pull and recreate) or a clean-up may take: the tool's own deadline, and
# the read timeout of a prune, which answers only when it is done.
ACTION_TIME_LIMIT = 15 * 60

_RECLAIMED = re.compile(r"Reclaimed \d+(?:\.\d)? [kMGT]?B\.")


def tool_names(kind: str, *, request_root: bool = True, as_user: bool = True) -> tuple[str, ...]:
    """The action tools a fix of `kind` gets: none for a kind that can't be carried out.
    A host fix gets `request_root` too, unless Vegapunk already runs as root; in root-only
    mode (`as_user` false: the user has no account on the host) it gets `request_root` only."""
    if kind == "host" and not as_user:
        return ("request_root",)
    if kind == "host" and not request_root:
        return ("host_command",)
    return {"container": CONTAINER_TOOLS, "docker": DOCKER_TOOLS, "host": HOST_TOOLS}.get(kind, ())


def host_outcome(result: ShellResult, timeout: int) -> Outcome:
    """A host command's result as the agent and the step see it: what ended it, then its
    output. It worked only if it exited 0."""
    if result.stopped:
        head = "Stopped by the administrator."
    elif result.timed_out:
        head = f"Stopped after {timeout} seconds, with everything it started."
    else:
        head = f"Exit code {result.exit_code}."
    output = result.output.rstrip()
    return Outcome(f"{head}\n{output}" if output else head, ok=result.exit_code == 0)


def succeeded(text: str) -> bool:
    """Whether an action tool's result says the action did what was asked."""
    return text in SUCCESS_SENTENCES or text == UP_TO_DATE or bool(_RECLAIMED.fullmatch(text))


def build_action_tools(
    actions: ContainerActions,
    *,
    kind: str = "container",
    container_id: str | None = None,
    stop_timeout: int,
    token: str | None = None,
    own_id: str | None = None,
    lock: "threading.Lock | None" = None,
    on_outcome: Callable[[str, dict, str, str], None] | None = None,
    before_update: Callable[[str, dict | None], None] | None = None,
    allowed: frozenset[str] | None = None,
    shell: HostShell | None = None,
    command_timeout: int = 60,
    secret: str | None = None,
    decider: Decider | None = None,
    cwd: str | None = None,
    on_request: Callable[[str, str, bool, str], None] | None = None,
    fix_id: int | None = None,
    finding_id: int | None = None,
    can_request_root: bool = True,
    user_is_root: bool = False,
    as_user: bool = True,
    on_refused: Callable[[], None] | None = None,
) -> list[ToolDef]:
    """`stop_timeout`: seconds Docker waits for the container to stop before killing it.
    `token` (the fix's id) names the copy an update keeps; `own_id` is Vegapunk's own
    container, which an update refuses. `on_outcome(tool, args, result, shown)` gets every
    result the tool body returns (the action's own, with its attributes, and what the model
    is shown), on the action's own thread, before the tool answers: the one place an
    action is recorded and counted. `before_update` is passed to an update (see
    `ContainerActions.run`). `allowed`, when given, is the only container actions the tool
    carries out (an Auto-fix approval: start and restart); others are refused unrun.
    A host command passes `decider` first: refused, it is not run and the step says so;
    asked about, it goes to `on_request(command, reason, as_root, source)` instead of
    running. `request_root` stores a request the same way and runs nothing. `user_is_root`:
    the user commands run as is root, which the decision point is told. `as_user` false is
    root-only mode: no `host_command`, only `request_root`. `on_refused()` is called for
    every action call that did not act (busy, not available, not allowed, refused, turned
    into a request), so the gate can hand its place in the action budget back."""
    decider = decider or AllowAll()
    guard = lock or threading.Lock()

    def unrun(result):
        """`result` of an action call that did not act: its budget place is handed back."""
        if on_refused is not None:
            try:
                on_refused()
            except Exception as exc:
                log.error("Could not hand back an action: %s", type(exc).__name__)
        return result

    def report(name: str, args: dict, text: str) -> str:
        if name == "host_command" and not hasattr(text, "ok"):
            # Only a command's own result says it worked: a refusal, BUSY or an error does not.
            text = Outcome(str(text), ok=False)
        # The API key is scrubbed by value too: a host command, as root, can read anything.
        safe = text.replace(secret, REDACTED) if secret else str(text)
        shown = limit_text(redact(safe), MAX_OUTPUT)
        if on_outcome is not None:
            try:
                on_outcome(name, args, text, shown)
            except Exception as exc:
                log.error("Could not record an action's result: %s", type(exc).__name__)
        return shown

    def guarded(name: str, args: dict, do: Callable[[], str]) -> str:
        if not guard.acquire(blocking=False):
            return unrun(report(name, args, BUSY))
        try:
            try:
                text = do()
            except DockerError as exc:  # it was tried: it counts
                text = str(exc)
            except CommandRefused as exc:  # refused before anything ran
                return unrun(report(name, args, str(exc)))
            except ValueError:
                return unrun(report(name, args, NOT_AVAILABLE))
            return report(name, args, text)
        finally:
            guard.release()

    @tool
    def container_action(action: Literal["start", "stop", "restart", "update"]) -> str:
        """Start, stop, restart or update the container this fix is about, and report the
        result. Update pulls the newest image for the container's own tag and recreates the
        container from it with the same settings; the old container is kept, stopped, so the
        administrator can roll back. An update can take several minutes.

        Args:
            action: What to do: start, stop, restart or update.
        """
        args = {"action": action}
        if container_id is None:
            return unrun(report("container_action", args, NOT_AVAILABLE))
        if allowed is not None and action not in allowed:
            return unrun(report("container_action", args, AUTO_ONLY))
        if action == "update":
            return guarded(
                "container_action",
                args,
                lambda: actions.run(
                    container_id,
                    "update",
                    stop_timeout=stop_timeout,
                    token=token,
                    own_id=own_id,
                    before_update=before_update,
                ),
            )
        return guarded(
            "container_action",
            args,
            lambda: actions.run(container_id, action, stop_timeout=stop_timeout),
        )

    @tool
    def docker_cleanup(what: Literal["dangling_images", "build_cache"]) -> str:
        """Free Docker's disk space and report how much was reclaimed. dangling_images
        removes images that have no tag and no container uses; build_cache removes Docker's
        build cache. Running containers and their images and volumes are not touched.

        Args:
            what: What to remove: dangling_images or build_cache.
        """
        return guarded(
            "docker_cleanup",
            {"what": what},
            lambda: actions.docker_cleanup(what, timeout=ACTION_TIME_LIMIT),
        )

    @tool
    def host_command(command: str) -> str:
        """Run one shell command on the host, as the user Vegapunk runs as (root only if
        Vegapunk itself runs as root), and report its exit code and output (the end of it,
        if long). Each command runs on its own in /bin/sh, starting in the folder your
        instructions name, so nothing (cd, variables) carries over to the next one. It has no
        input: never run anything that asks a question or opens a pager. It is stopped, with
        everything it started, after the fix's command time limit.

        Args:
            command: The shell command to run.
        """
        args = {"command": command}
        if shell is None:
            return unrun(report("host_command", args, NOT_AVAILABLE))

        try:
            check_command(command)
        except CommandRefused as exc:
            return unrun(report("host_command", args, Outcome(str(exc), ok=False)))
        try:
            verdict = decider.decide(
                Check(command, user_is_root, cwd, fix_id or 0, finding_id, "agent")
            )
            decision, why = verdict.decision, verdict.reason
        except Exception as exc:
            log.error("The decision point failed: %s", type(exc).__name__)
            decision, why = "refuse", "the decision could not be made."
        if decision not in ("allow", "ask"):  # fail closed: only "allow" runs a command
            why = why if decision == "refuse" else "unknown decision."
            return unrun(report("host_command", args, Outcome(refused_text(why), ok=False)))
        if decision == "ask":
            if on_request is None:
                return unrun(report("host_command", args, NOT_AVAILABLE))
            on_request(command, why, user_is_root, "decision")  # runs where the user's commands do
            return unrun(ASKED_DECISION)  # a request, not a step: nothing ran
        return guarded(
            "host_command",
            args,
            lambda: host_outcome(
                shell.run(command, command_timeout, cwd=cwd, fix_id=fix_id), command_timeout
            ),
        )

    @tool
    def request_root(command: str, reason: str) -> str:
        """Ask the administrator to run one shell command as root on the host. It runs
        nothing now: the administrator sees the exact command and your reason and decides.
        If the fix has requests when you finish, it waits for the decision. Requests run one
        at a time, in the order you ask them, and the administrator may stop after any of
        them: ask them in the order they must run, one command per request, and don't ask for
        a later step that depends on the output of an earlier one you haven't seen. Use it
        only for what needs root, and never write sudo.

        Args:
            command: The exact shell command to run as root.
            reason: One line, up to 200 characters, on why root is needed.
        """
        if shell is None or on_request is None:
            return NOT_AVAILABLE
        try:
            check_command(command)
        except CommandRefused as exc:
            return str(exc)
        reason = " ".join(str(reason or "").split())
        if not reason or len(reason) > MAX_REASON or not reason.isprintable():
            return f"Give a reason of one line, up to {MAX_REASON} characters."
        on_request(command, reason, True, "agent")
        return ASKED_ROOT

    tools = {
        "container_action": container_action,
        "docker_cleanup": docker_cleanup,
        "host_command": host_command,
        "request_root": request_root,
    }
    names = tool_names(kind, request_root=can_request_root, as_user=as_user)
    return [tools[name] for name in names]
