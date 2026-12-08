import json

from fastapi import Depends, HTTPException, Request

APP_HEADER = "x-requested-with"
APP_HEADER_VALUE = "vegapunk"
MISSING_HEADER = "Missing request header."
# Methods that change nothing, so they need no header. Everything else under /api does.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Sign-out must work from anywhere (a plain link or form): it only ends the caller's session.
NO_HEADER_PATHS = frozenset({"/api/auth/sign-out"})

SECURITY_HEADERS = (
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
)


def require_app_header(request: Request) -> None:
    """A custom header cannot be sent by a plain form, a frame or a link, nor across origins
    without CORS, so a same-site page can't make the browser write on the admin's behalf.
    `AppHeaderMiddleware` checks it for every write; this dependency says so at the route."""
    if request.headers.get(APP_HEADER) != APP_HEADER_VALUE:
        raise HTTPException(403, MISSING_HEADER)


AppHeader = Depends(require_app_header)


def needs_app_header(method: str, path: str) -> bool:
    """Whether a request must carry the app header: every write under /api but sign-out,
    whatever its body (health, setup and sign-in included)."""
    if method.upper() in SAFE_METHODS or path in NO_HEADER_PATHS:
        return False
    return path == "/api" or path.startswith("/api/")


class AppHeaderMiddleware:
    """Refuses (403) a write under /api that lacks `X-Requested-With: vegapunk`, before any
    route runs, so no route can be left out by forgetting a dependency. On its own subdomain
    Vegapunk's siblings are still the same site, so SameSite=Lax does not stop their forms."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and needs_app_header(scope["method"], scope["path"]):
            sent = [v for k, v in scope["headers"] if k == APP_HEADER.encode()]
            if sent != [APP_HEADER_VALUE.encode()]:
                body = json.dumps({"detail": MISSING_HEADER}).encode()
                await send(
                    {
                        "type": "http.response.start",
                        "status": 403,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Adds the security headers to every response, the API's and the frontend's: no page may
    frame Vegapunk (clickjacking), no type sniffing, and no address sent to other sites."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message) -> None:
            if message["type"] == "http.response.start":
                names = {k.lower() for k, _ in message.get("headers", ())}
                extra = [(k, v) for k, v in SECURITY_HEADERS if k not in names]
                message = {**message, "headers": [*message.get("headers", ()), *extra]}
            await send(message)

        await self.app(scope, receive, with_headers)
