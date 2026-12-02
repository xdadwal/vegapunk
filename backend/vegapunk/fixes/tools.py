"""The executor's one action tool: start, stop or restart the fix's own container.

The container id is closed over, so the model can choose an action but never a container.
Failures come back as a short sentence rather than an exception.
"""

from typing import Literal

from logpose import ToolDef, tool

from vegapunk.ai.redact import limit_text, redact
from vegapunk.host.actions import ContainerActions
from vegapunk.host.docker import DockerError

ACTION_TOOL_NAMES = ("container_action",)
MAX_OUTPUT = 2_000


def build_action_tools(
    actions: ContainerActions, *, container_id: str, stop_timeout: int
) -> list[ToolDef]:
    """`stop_timeout`: seconds Docker waits for the container to stop before killing it."""

    @tool
    def container_action(action: Literal["start", "stop", "restart"]) -> str:
        """Start, stop or restart the container this fix is about, and report the result.

        Args:
            action: What to do: start, stop or restart.
        """
        try:
            text = actions.run(container_id, action, stop_timeout=stop_timeout)
        except DockerError as exc:
            text = str(exc)
        except ValueError:
            text = "That action isn't available."
        return limit_text(redact(text), MAX_OUTPUT)

    return [container_action]
