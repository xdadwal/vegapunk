"""The one module that changes a container: start, stop and restart.

`host/docker.py` stays read-only. Nothing else in Vegapunk may change a container, and this
module is called only for a fix the administrator has approved. The public methods are pinned
by a test; adding one is a deliberate, reviewed step.
"""

import contextlib
import re
import socket
from pathlib import Path
from typing import Any, Literal

import docker
import docker.errors

from vegapunk.host.docker import DockerError, _describe
from vegapunk.options import Options

ContainerAction = Literal["start", "stop", "restart"]

# Seconds the HTTP read timeout outlasts Docker's stop timeout, so a slow stop or restart does
# not look like an outage.
CLIENT_MARGIN = 10
# The read timeout of a client built before any fix (to find Vegapunk's own container): the
# default Docker stop timeout plus the margin, as the first fix at the defaults would use.
DEFAULT_CLIENT_TIMEOUT = (
    int(Options.defaults().fixes.docker_stop_timeout.total_seconds()) + CLIENT_MARGIN
)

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
        self._own_client = client is None  # one given to us is never replaced
        self._timeout: int | None = None  # the read timeout our client was built with
        self._proc_self = proc_self

    def _docker(self, timeout: int | None = None) -> Any:
        """The client; built again when a fix needs a different read timeout."""
        if (
            self._own_client
            and self._client is not None
            and timeout is not None
            and timeout != self._timeout
        ):
            old, self._client = self._client, None
            with contextlib.suppress(Exception):
                old.close()
        if self._client is None:
            self._timeout = timeout or DEFAULT_CLIENT_TIMEOUT
            self._client = docker.DockerClient(base_url=self._url, timeout=self._timeout)
        return self._client

    def run(self, container_id: str, action: ContainerAction, *, stop_timeout: int) -> str:
        """`stop_timeout` is how many seconds Docker waits for the container to stop before it
        kills it (`fixes.docker_stop_timeout`)."""
        if action not in ("start", "stop", "restart"):
            raise ValueError(f"Unknown container action: {action!r}")
        try:
            client = self._docker(stop_timeout + CLIENT_MARGIN)
            container = client.containers.get(container_id)
            if action == "start":
                container.start()
                return STARTED
            if action == "stop":
                container.stop(timeout=stop_timeout)
                return STOPPED
            container.restart(timeout=stop_timeout)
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
