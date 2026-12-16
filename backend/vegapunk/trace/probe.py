"""The Test button: one empty OTLP request to the destination. It sends no trace."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping

import httpx

from vegapunk.trace.store import Destination

TIMEOUT = 10.0  # seconds for the whole request, connecting and reading included
EMPTY = b'{"resourceSpans":[]}'

Post = Callable[[str, Mapping[str, str]], Awaitable[int]]


async def post_empty(endpoint: str, headers: Mapping[str, str]) -> int:
    """POST an empty OTLP/HTTP JSON request; the status code. Redirects are not followed.
    Raises httpx's errors when the platform can't be reached, TimeoutError past `TIMEOUT`."""
    sent = {**headers, "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
        # httpx's timeout is per phase: the whole request is bounded here.
        async with asyncio.timeout(TIMEOUT):
            response = await client.post(endpoint, content=EMPTY, headers=sent)
    return response.status_code


async def try_destination(target: Destination, post: Post = post_empty) -> tuple[bool, str]:
    """Whether the destination takes traces, and a sentence saying so. Never the error's own
    text (it may quote a header), only its type."""
    try:
        status = await post(target.endpoint, target.headers)
    except Exception as exc:
        return False, f"Couldn't reach {target.host} ({type(exc).__name__})."
    if 200 <= status < 300:
        return True, f"{target.host} accepted the request (HTTP {status})."
    if status in (401, 403):
        return False, f"{target.host} refused the key or headers (HTTP {status})."
    if status == 404:
        return False, f"Nothing answers at that path on {target.host} (HTTP 404): check the URL."
    return False, f"{target.host} answered with HTTP {status}."
