"""A stand-in for Docker that serves one scenario's containers and log lines.

It is a `DockerHost`, so it fits wherever the real one does, but it never opens a client:
reaching for the real Docker from an eval is an error, not a fallback.
"""

import hashlib
import re
from datetime import datetime, timedelta

from vegapunk.evals.scenario import Container, Scenario
from vegapunk.host.docker import DockerError, DockerHost

VERSION = "27.0.0-eval"
LOG_SPACING = timedelta(seconds=2)  # between unstamped lines, ending at the latest one
_STAMPED = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2}) ")


def container_id(name: str) -> str:
    """A Docker-shaped id that is the same for a name in every run."""
    return hashlib.sha256(f"vegapunk-eval:{name}".encode()).hexdigest()


def stamp(at: datetime) -> str:
    """Docker's own log timestamp: UTC with nanoseconds."""
    return at.strftime("%Y-%m-%dT%H:%M:%S.%f") + "000Z"


def finished_at(container: Container, now: datetime) -> datetime | None:
    if container.finished_at_offset_s is None:
        return None
    return now - timedelta(seconds=container.finished_at_offset_s)


def started_at(container: Container, now: datetime) -> datetime:
    """When the container last started: after its last restart, else an hour before now."""
    if container.restart_history:
        newest = min(r.offset_s for r in container.restart_history)
        return now - timedelta(seconds=newest)
    return now - timedelta(hours=1)


class ScenarioDocker(DockerHost):
    def __init__(self, scenario: Scenario, now: datetime) -> None:
        super().__init__("eval://scenario")
        self._now = now
        self._by_id = {container_id(c.name): c for c in scenario.containers}
        self._logs = {
            container_id(c.name): self._stamped(c, scenario.logs.get(c.name, ()))
            for c in scenario.containers
        }
        self._samples = {
            container_id(name): points[-1] if points else None
            for name, points in scenario.metrics.containers.items()
        }
        self.log_reads: list[tuple[str, int]] = []

    def _docker(self):
        raise DockerError("An eval never talks to the real Docker.")

    def _stamped(self, container: Container, lines: tuple[str, ...]) -> list[str]:
        # An exited container's output ends when it stopped; a running one's just now.
        last = finished_at(container, self._now) or self._now - timedelta(seconds=5)
        out = []
        for i, line in enumerate(lines):
            if _STAMPED.match(line):
                out.append(line)
            else:
                out.append(f"{stamp(last - LOG_SPACING * (len(lines) - 1 - i))} {line}")
        return out

    def ping(self) -> None:
        return None

    def info(self) -> dict:
        return {
            "Name": "eval-host",
            "OperatingSystem": "Debian GNU/Linux 12 (eval)",
            "NCPU": 4,
            "MemTotal": 16 * 1024**3,
            "ServerVersion": VERSION,
        }

    def version(self) -> str:
        return VERSION

    def list_containers(self) -> list[dict]:
        return [self._attrs(cid, c) for cid, c in self._by_id.items()]

    def _attrs(self, cid: str, c: Container) -> dict:
        finished = finished_at(c, self._now)
        state: dict = {
            "Status": c.state,
            "Running": c.state == "running",
            "OOMKilled": c.oom_killed,
            "ExitCode": c.exit_code or 0,
            "StartedAt": stamp(started_at(c, self._now)),
            "FinishedAt": stamp(finished) if finished else "0001-01-01T00:00:00Z",
        }
        if c.health is not None:
            state["Health"] = {"Status": c.health}
        return {
            "Id": cid,
            "Name": f"/{c.name}",
            "Config": {"Image": c.image},
            "State": state,
            "RestartCount": sum(r.count for r in c.restart_history),
        }

    def container_stats(self, container_id: str) -> dict | None:
        if container_id not in self._by_id:
            return None
        sample = self._samples.get(container_id)
        if sample is None:
            return {"memory_stats": {}, "cpu_stats": {}}
        return {
            "memory_stats": {"usage": sample.mem_used, "limit": sample.mem_limit},
            "cpu_stats": {"cpu_pct": sample.cpu_pct},
        }

    def container_logs(self, container_id: str, tail: int, max_bytes: int) -> list[str] | None:
        """The last `tail` lines, from at most the newest `max_bytes` of them (whole lines),
        as Docker gives them. None for a container the scenario does not have."""
        if container_id not in self._by_id:
            return None
        self.log_reads.append((container_id, tail))
        lines = self._logs[container_id][-tail:] if tail > 0 else []
        kept: list[str] = []
        size = 0
        for line in reversed(lines):
            size += len(line.encode()) + 1
            if size > max_bytes:
                break
            kept.append(line)
        return list(reversed(kept))
