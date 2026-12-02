"""The executor's action tools: one per kind of fix.

A container fix gets `container_action` (start, stop, restart or update the fix's own
container); a Docker fix gets `docker_cleanup` (remove dangling images or the build cache).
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

from vegapunk.ai.redact import limit_text, redact
from vegapunk.host.actions import SUCCESS_SENTENCES, UP_TO_DATE, ContainerActions
from vegapunk.host.docker import DockerError

log = logging.getLogger(__name__)

CONTAINER_TOOLS = ("container_action",)
DOCKER_TOOLS = ("docker_cleanup",)
ACTION_TOOL_NAMES = CONTAINER_TOOLS + DOCKER_TOOLS
MAX_OUTPUT = 2_000
# Seconds an update (pull and recreate) or a clean-up may take: the tool's own deadline, and
# the read timeout of a prune, which answers only when it is done.
ACTION_TIME_LIMIT = 15 * 60

BUSY = (
    "Another action is still running. Check the container with the read tools before trying again."
)
NOT_AVAILABLE = "That action isn't available."
AUTO_ONLY = (
    "This fix was approved by Auto-fix, which may only start or restart. Stopping and "
    "updating always ask: say so in your report."
)
_RECLAIMED = re.compile(r"Reclaimed \d+(?:\.\d)? [kMGT]?B\.")


def tool_names(kind: str) -> tuple[str, ...]:
    """The action tools a fix of `kind` gets: none for a kind that can't be carried out."""
    return {"container": CONTAINER_TOOLS, "docker": DOCKER_TOOLS}.get(kind, ())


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
) -> list[ToolDef]:
    """`stop_timeout`: seconds Docker waits for the container to stop before killing it.
    `token` (the fix's id) names the copy an update keeps; `own_id` is Vegapunk's own
    container, which an update refuses. `on_outcome(tool, args, result, shown)` gets every
    result the tool body returns (the action's own, with its attributes, and what the model
    is shown), on the action's own thread, before the tool answers: the one place an
    action is recorded and counted. `before_update` is passed to an update (see
    `ContainerActions.run`). `allowed`, when given, is the only container actions the tool
    carries out (an Auto-fix approval: start and restart); others are refused unrun."""
    guard = lock or threading.Lock()

    def report(name: str, args: dict, text: str) -> str:
        shown = limit_text(redact(text), MAX_OUTPUT)
        if on_outcome is not None:
            try:
                on_outcome(name, args, text, shown)
            except Exception as exc:
                log.error("Could not record an action's result: %s", type(exc).__name__)
        return shown

    def guarded(name: str, args: dict, do: Callable[[], str]) -> str:
        if not guard.acquire(blocking=False):
            return report(name, args, BUSY)
        try:
            try:
                text = do()
            except DockerError as exc:
                text = str(exc)
            except ValueError:
                text = NOT_AVAILABLE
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
            return report("container_action", args, NOT_AVAILABLE)
        if allowed is not None and action not in allowed:
            return report("container_action", args, AUTO_ONLY)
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

    tools = {"container_action": container_action, "docker_cleanup": docker_cleanup}
    return [tools[name] for name in tool_names(kind)]
