"""Thinking checks running in the background: at most one per server, polled by the page.

A check can take minutes on a local model, so it is not held open as one request: the page
starts it and reads its progress. The API key lives only in the running task.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from vegapunk.ai.reasoning import MAX_REQUESTS

log = logging.getLogger(__name__)


@dataclass
class Probe:
    base_url: str
    model: str
    state: str = "running"  # running, done, failed
    request: int = 0  # the request being made, 1 to MAX_REQUESTS
    error: str | None = None
    task: asyncio.Task | None = field(default=None, repr=False)

    def payload(self) -> dict:
        return {
            "state": self.state,
            "model": self.model,
            "request": self.request,
            "max_requests": MAX_REQUESTS,
            "error": self.error,
        }


class Busy(Exception):
    """Another model's check is running for this server."""

    def __init__(self, probe: Probe) -> None:
        super().__init__(probe.model)
        self.probe = probe


class Probes:
    def __init__(self) -> None:
        self._by_url: dict[str, Probe] = {}

    def get(self, base_url: str, model: str) -> Probe | None:
        probe = self._by_url.get(base_url)
        return probe if probe is not None and probe.model == model else None

    def start(self, base_url: str, model: str, run: Callable[[Probe], Awaitable[None]]) -> Probe:
        """Start a check, or give the one already running for this server and model (a second
        click or tab costs nothing). Raises Busy if another model's check is running there."""
        current = self._by_url.get(base_url)
        if current is not None and current.state == "running":
            if current.model == model:
                return current
            raise Busy(current)
        probe = Probe(base_url, model)
        self._by_url[base_url] = probe

        async def body() -> None:
            try:
                await run(probe)
            except asyncio.CancelledError:
                probe.state, probe.error = "failed", "The check was stopped."
                raise
            except Exception as exc:  # never leave a check "running"
                log.error("A thinking check failed: %s", type(exc).__name__)
                probe.state = "failed"
                probe.error = probe.error or "The check hit a problem."

        probe.task = asyncio.create_task(body())
        return probe

    async def shutdown(self) -> None:
        tasks = [p.task for p in self._by_url.values() if p.task and not p.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
