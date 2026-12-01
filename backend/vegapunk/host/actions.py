"""The one module that changes a container: start, stop and restart.

`host/docker.py` stays read-only. Nothing else in Vegapunk may change a container, and this
module is called only for a fix the administrator has approved. The public methods are pinned
by a test; adding one is a deliberate, reviewed step.
"""

import re
import socket
from pathlib import Path
from typing import Any, Literal

import docker
import docker.errors

from vegapunk.host.docker import DockerError, _describe

ContainerAction = Literal["start", "stop", "restart"]

TIMEOUT = 30  # seconds Docker waits for a container to stop before killing it
# The HTTP read timeout must outlast a stop or restart, or a slow stop looks like an outage.
CLIENT_TIMEOUT = TIMEOUT + 10

PROC_SELF = Path("/proc/self")
# Docker bind-mounts these per-container files from its own directory for the container.
_MOUNT_ID = re.compile(r"/docker/containers/([0-9a-f]{64})/(?:hostname|resolv\.conf)(?:\s|$)")
_CGROUP_ID = re.compile(r"(?<![0-9a-f])([0-9a-f]{64})(?![0-9a-f])")
MAX_PROC_READ = 256_000


STARTED = "Started."
STOPPED = "Stopped."
RESTARTED = "Restarted."
SUCCESS_SENTENCES = (STARTED, STOPPED, RESTARTED)


class ContainerActions:
    def __init__(self, url: str, client: Any = None, proc_self: Path = PROC_SELF) -> None:
        self._url = url
        self._client = client
        self._proc_self = proc_self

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
                return STARTED
            if action == "stop":
                container.stop(timeout=TIMEOUT)
                return STOPPED
            container.restart(timeout=TIMEOUT)
            return RESTARTED
        except docker.errors.NotFound:
            return "The container is gone."
        except DockerError:
            raise
        except Exception as exc:
            raise DockerError(_describe(exc, self._url)) from exc

    def own_id(self) -> str | None:
        """The full id of the container Vegapunk runs in, or None when it can't be found.

        Docker first, by the hostname (a container's default hostname is its short id); then
        the id in this process's mount table (Docker mounts the container's own `hostname`
        and `resolv.conf`), then in its cgroup path. Never raises.
        """
        try:
            return self._docker().containers.get(socket.gethostname()).id
        except Exception:
            pass
        for name, pattern in (("mountinfo", _MOUNT_ID), ("cgroup", _CGROUP_ID)):
            found = self._proc_id(name, pattern)
            if found is not None:
                return found
        return None

    def _proc_id(self, name: str, pattern: re.Pattern[str]) -> str | None:
        try:
            with open(self._proc_self / name, encoding="utf-8", errors="replace") as f:
                text = f.read(MAX_PROC_READ)
        except Exception:
            return None
        match = pattern.search(text)
        return match.group(1) if match else None
