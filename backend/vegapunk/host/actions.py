"""The one module that changes a container: start, stop and restart.

`host/docker.py` stays read-only. Nothing else in Vegapunk may change a container, and this
module is called only for a fix the administrator has approved. The public methods are pinned
by a test; adding one is a deliberate, reviewed step.
"""

import socket
from typing import Any, Literal

import docker
import docker.errors

from vegapunk.host.docker import DockerError, _describe

ContainerAction = Literal["start", "stop", "restart"]

TIMEOUT = 30  # seconds Docker waits for a container to stop before killing it
# The HTTP read timeout must outlast a stop or restart, or a slow stop looks like an outage.
CLIENT_TIMEOUT = TIMEOUT + 10


class ContainerActions:
    def __init__(self, url: str, client: Any = None) -> None:
        self._url = url
        self._client = client

    def _docker(self) -> Any:
        if self._client is None:
            self._client = docker.DockerClient(base_url=self._url, timeout=CLIENT_TIMEOUT)
        return self._client

    def run(self, container_id: str, action: ContainerAction) -> str:
        if action not in ("start", "stop", "restart"):
            raise ValueError(f"Unknown container action: {action!r}")
        try:
            container = self._docker().containers.get(container_id)
            if action == "start":
                container.start()
                return "Started."
            if action == "stop":
                container.stop(timeout=TIMEOUT)
                return "Stopped."
            container.restart(timeout=TIMEOUT)
            return "Restarted."
        except docker.errors.NotFound:
            return "The container is gone."
        except DockerError:
            raise
        except Exception as exc:
            raise DockerError(_describe(exc, self._url)) from exc

    def own_id(self) -> str | None:
        """The full id of the container Vegapunk runs in, or None outside Docker."""
        try:
            return self._docker().containers.get(socket.gethostname()).id
        except Exception:
            return None
