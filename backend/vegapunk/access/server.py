"""The /mcp endpoint: Streamable HTTP, stateless, JSON responses, for external agents.

Before a request reaches the MCP layer it passes, in this order: only POST is served (any
other method is 405, so no stream is ever opened); a request from a browser (one carrying
`Origin` or `Sec-Fetch-Site`) is refused, whatever site it names, since no browser is a
legitimate client and a DNS-rebinding page can make its origin look like Vegapunk's own; a
body over MAX_BODY is 413; the bearer token is hashed and looked up. A working token always
passes and clears its address's count of wrong tokens; a wrong one counts, and an address
with MAX_FAILURES of them within LOCKOUT (sign-in's constants) gets 429 for its wrong tokens
until the lockout ends. The session cookie is never read here, and the app-header rule of
/api does not apply: a browser never sends a bearer token on its own. The token found is put
in the request's scope for the tools, which check its scope.
"""

import asyncio
import json
import logging
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from mcp.server.transport_security import TransportSecuritySettings

from vegapunk.access import tokens
from vegapunk.access.tools import SCOPE_KEY, build_server
from vegapunk.auth.sessions import LOCKOUT, MAX_FAILURES
from vegapunk.db import connect

log = logging.getLogger(__name__)

PATH = "/mcp"
MAX_BODY = 1024 * 1024  # bytes of one request; a tool call is a few hundred
BROWSER = "Browsers may not use Vegapunk's MCP endpoint: connect an MCP client instead."
NOT_POST = "Only POST is served here: Vegapunk's MCP endpoint is stateless and has no streams."
TOO_LARGE = f"A request may be at most {MAX_BODY // 1024} KiB."
NO_TOKEN = "An access token is needed: send `Authorization: Bearer vp_…`."
BAD_TOKEN = "That access token is unknown, revoked or expired."
LOCKED = f"Paused after {MAX_FAILURES} wrong access tokens."
NOT_READY = "Vegapunk is starting. Try again in a moment."
MAX_ADDRESSES = 1_024  # addresses whose wrong tokens are remembered


class Lockout:
    """Wrong tokens per client address, in memory: MAX_FAILURES within LOCKOUT lock that
    address out, for wrong tokens only, until the oldest of them is LOCKOUT old (wrong tokens
    sent while it is locked out don't count). A working token is never refused and clears
    the count. A restart forgets them. Behind a reverse proxy every client has the proxy's
    address, so they share one count; a client with a working token is never held up by it."""

    def __init__(self) -> None:
        self._failures: dict[str, deque[datetime]] = {}

    def _recent(self, address: str, now: datetime) -> deque[datetime]:
        times = self._failures.get(address, deque())
        while times and times[0] <= now - LOCKOUT:
            times.popleft()
        return times

    def locked_until(self, address: str, now: datetime) -> datetime | None:
        times = self._recent(address, now)
        if len(times) < MAX_FAILURES:
            return None
        return times[-MAX_FAILURES] + LOCKOUT

    def fail(self, address: str, now: datetime) -> None:
        times = self._recent(address, now)
        times.append(now)
        while len(times) > MAX_FAILURES:
            times.popleft()
        self._failures.pop(address, None)
        self._failures[address] = times  # newest last, so the stalest come first
        self._prune(now)

    def _prune(self, now: datetime) -> None:
        """Forget addresses whose newest failure is past LOCKOUT, and the stalest beyond
        MAX_ADDRESSES. The dict is ordered by newest failure, so both stop at the first kept."""
        while self._failures:
            oldest = next(iter(self._failures))
            times = self._failures[oldest]
            if len(self._failures) <= MAX_ADDRESSES and times and times[-1] > now - LOCKOUT:
                break
            del self._failures[oldest]

    def clear(self, address: str) -> None:
        self._failures.pop(address, None)

    def __len__(self) -> int:
        return len(self._failures)


def _header(scope, name: bytes) -> str | None:
    for key, value in scope["headers"]:
        if key == name:
            return value.decode("latin-1")
    return None


def from_browser(scope) -> bool:
    """A browser sends Origin on a cross-origin or POST request, and modern ones send
    Sec-Fetch-Site on every request; an MCP client sends neither."""
    return _header(scope, b"origin") is not None or _header(scope, b"sec-fetch-site") is not None


async def _answer(send, status: int, detail: str, headers: list | None = None) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                *(headers or []),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _read_body(receive) -> bytes | None:
    """The whole body, or None once it passes MAX_BODY (the rest is left unread)."""
    chunks, size = [], 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return b"".join(chunks)  # the client went away; the SDK sees what came
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > MAX_BODY:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replay(body: bytes, receive):
    """A `receive` that gives the buffered body once, then waits on the real one (for a
    disconnect)."""
    sent = False

    async def replay():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


class McpMiddleware:
    """Serves /mcp ahead of the routes (so the frontend's fallback never sees it) and hands
    everything else on. Added inside the security-headers middleware, so its answers carry
    them too."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if path != PATH and not path.startswith(PATH + "/"):
            await self.app(scope, receive, send)
            return
        if path != PATH:
            await _answer(send, 404, "Not found.")
            return
        if scope["method"] != "POST":
            await _answer(send, 405, NOT_POST, [(b"allow", b"POST")])
            return
        if from_browser(scope):
            await _answer(send, 403, BROWSER)
            return
        length = _header(scope, b"content-length")
        if length is not None and not length.isdigit():
            await _answer(send, 400, "Bad Content-Length.")
            return
        if length is not None and int(length) > MAX_BODY:
            await _answer(send, 413, TOO_LARGE)
            return
        vegapunk = scope["app"]
        lockout: Lockout = vegapunk.state.mcp_lockout
        auth = _header(scope, b"authorization") or ""
        scheme, _, token = auth.partition(" ")
        token = token.strip()
        challenge = [(b"www-authenticate", b'Bearer realm="vegapunk"')]
        if scheme.lower() != "bearer" or not token:
            await _answer(send, 401, NO_TOKEN, challenge)
            return
        now = datetime.now(UTC)
        address = (scope.get("client") or ("unknown",))[0]
        found = await asyncio.to_thread(_lookup, vegapunk.state.settings.db_path, token, now)
        if found is None:
            until = lockout.locked_until(address, now)
            if until is not None:
                seconds = max(1, int((until - now).total_seconds()))
                await _answer(send, 429, LOCKED, [(b"retry-after", str(seconds).encode())])
                return
            lockout.fail(address, now)
            await _answer(send, 401, BAD_TOKEN, challenge)
            return
        lockout.clear(address)
        body = await _read_body(receive)
        if body is None:
            await _answer(send, 413, TOO_LARGE)
            return
        manager = getattr(vegapunk.state, "mcp_manager", None)
        if manager is None:
            await _answer(send, 503, NOT_READY)
            return
        await manager.handle_request({**scope, SCOPE_KEY: found}, _replay(body, receive), send)


def _lookup(db_path, token: str, now: datetime) -> dict | None:
    """The working token, or None. Only reads: the tool call records the use."""
    conn = connect(db_path)
    try:
        return tokens.lookup(conn, token, now)
    finally:
        conn.close()


@asynccontextmanager
async def serving(app) -> AsyncIterator[None]:
    """Run the MCP server for the app's lifetime. A session manager runs only once, so each
    start of the app makes a new one."""
    server = build_server(app)
    server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_BODY,  # McpMiddleware refuses larger bodies first
        # McpMiddleware refuses every browser request, which is what the SDK's check guards
        # against; the SDK's own check would need Vegapunk's names listed up front.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    manager = server.session_manager
    async with manager.run():
        app.state.mcp_manager = manager
        try:
            yield
        finally:
            app.state.mcp_manager = None
