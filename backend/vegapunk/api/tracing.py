"""Trace export settings: `GET`/`PUT /api/settings/tracing`, the Test button and Send now."""

import asyncio
from dataclasses import replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictBool

from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.trace.probe import try_destination
from vegapunk.trace.store import (
    MAX_HEADERS,
    SAME_HEADER,
    TOO_MANY_HEADERS,
    TraceSettings,
    clean_header_name,
    clean_header_value,
    clean_key,
    clean_url,
    load_trace,
    save_trace,
    trace_payload,
)

router = APIRouter(prefix="/api/settings/tracing")
Admin_ = Annotated[Admin, Depends(require_admin)]

NEEDS_KEYS = "Enter the public key and the secret key."
NEEDS_LANGFUSE = "Enter the Langfuse address."
NEEDS_URL = "Enter the traces URL."
NEEDS_VALUE = "Enter a value for the header {name}."
SECRET_AGAIN = "Enter the secret key again for the new address."
HEADER_AGAIN = "Enter the value of the header {name} again for the new address."
NOT_ON = "Trace export is off or not set up: turn it on and save first."
NOT_SENDING = "Traces are only sent while Vegapunk captures data, and capture is off here."


class HeaderIn(BaseModel):
    name: str
    value: str | None = None  # None keeps the saved value, if it was saved for this URL


class TraceIn(BaseModel):
    enabled: StrictBool = False
    destination: Literal["langfuse", "otlp"] = "langfuse"
    langfuse_region: Literal["eu", "us", "self"] = "eu"
    langfuse_url: str | None = None
    public_key: str | None = None
    secret_key: str | None = None  # left out or None keeps the saved one; "" clears it
    otlp_url: str | None = None
    otlp_headers: list[HeaderIn] | None = None  # left out or None keeps the saved headers
    capture_content: StrictBool = True
    interval_minutes: Literal[1, 5, 15, 60] = 5


def settings_from(body: TraceIn, saved: TraceSettings) -> TraceSettings:
    """The settings `body` asks for, saved secrets filling what it leaves out. Only the chosen
    destination's fields are read and checked; the other destination keeps what was saved, so
    a field the page hides can never fail a save. A saved secret is kept only for the endpoint
    it was saved for (the secret key for the Langfuse address, header values for the traces
    URL): for another one it must be typed again, so a changed address can never receive it.
    ValueError with a sentence for the page when something is wrong."""
    common = {
        "enabled": body.enabled,
        "destination": body.destination,
        "capture_content": body.capture_content,
        "interval_minutes": body.interval_minutes,
    }
    if body.destination == "otlp":
        url = clean_url(body.otlp_url, "The traces URL")
        headers = _headers(body, saved, url)
        return replace(
            saved,
            **common,
            otlp_url=url,
            otlp_headers=headers,
            headers_for=url if headers else None,
        )

    region = body.langfuse_region
    # The address is a field only for a self-hosted Langfuse; otherwise it stays as saved.
    address = (
        clean_url(body.langfuse_url, "The Langfuse address")
        if region == "self"
        else saved.langfuse_url
    )
    endpoint = TraceSettings(langfuse_region=region, langfuse_url=address).langfuse_endpoint()
    if body.secret_key is None:
        secret = saved.secret_key
        if secret and saved.secret_for != endpoint:
            raise ValueError(SECRET_AGAIN)
    else:
        secret = clean_key(body.secret_key, "secret key")
    return replace(
        saved,
        **common,
        langfuse_region=region,
        langfuse_url=address,
        public_key=clean_key(body.public_key, "public key", colon=False),
        secret_key=secret,
        secret_for=endpoint if secret else None,
    )


def _headers(body: TraceIn, saved: TraceSettings, url: str | None) -> tuple[tuple[str, str], ...]:
    """The OTLP headers `body` asks for, a value left out taken from the saved header of that
    name, and only while the saved headers are for `url`."""
    known = {name.lower(): value for name, value in saved.otlp_headers}
    rows = (
        body.otlp_headers
        if body.otlp_headers is not None
        else [HeaderIn(name=n, value=None) for n, _ in saved.otlp_headers]
    )
    if len(rows) > MAX_HEADERS:
        raise ValueError(TOO_MANY_HEADERS)
    headers: list[tuple[str, str]] = []
    for item in rows:
        name = clean_header_name(item.name)
        if item.value is None:
            value = known.get(name.lower())
            if value is None:
                raise ValueError(NEEDS_VALUE.format(name=name))
            if saved.headers_for != url:
                raise ValueError(HEADER_AGAIN.format(name=name))
        else:
            value = clean_header_value(item.value)
        headers.append((name, value))
    if len({n.lower() for n, _ in headers}) != len(headers):
        raise ValueError(SAME_HEADER)
    return tuple(headers)


def missing(s: TraceSettings) -> str | None:
    """What the destination still needs, or None when it is complete."""
    if s.destination == "otlp":
        if not s.otlp_url:
            return NEEDS_URL
        return HEADER_AGAIN.format(name=s.otlp_headers[0][0]) if s.headers_moved else None
    if s.langfuse_region == "self" and not s.langfuse_url:
        return NEEDS_LANGFUSE
    if s.secret_moved:
        return SECRET_AGAIN
    return None if s.public_key and s.secret_key else NEEDS_KEYS


def _build(body: TraceIn, conn, crypto_key: bytes) -> TraceSettings:
    try:
        return settings_from(body, load_trace(conn, crypto_key))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("")
def get_tracing(conn: Db, request: Request, _: Admin_) -> dict:
    return trace_payload(conn, request.app.state.crypto_key)


@router.put("")
def put_tracing(body: TraceIn, conn: Db, request: Request, _: Admin_) -> dict:
    s = _build(body, conn, request.app.state.crypto_key)
    need = missing(s)
    if s.enabled and need is not None:
        raise HTTPException(422, f"{need[:-1]} to turn trace export on.")
    save_trace(conn, request.app.state.crypto_key, s)
    return trace_payload(conn, request.app.state.crypto_key)


@router.delete("/secret")
def remove_secret(conn: Db, request: Request, _: Admin_) -> dict:
    """Forget the Langfuse secret key, and nothing else; a Langfuse export turns off with it,
    since it can't send without it."""
    key = request.app.state.crypto_key
    s = load_trace(conn, key)
    enabled = s.enabled and s.destination != "langfuse"
    save_trace(conn, key, replace(s, secret_key=None, secret_for=None, enabled=enabled))
    return trace_payload(conn, key)


@router.post("/test")
async def test_tracing(body: TraceIn, conn: Db, request: Request, _: Admin_) -> dict:
    s = await asyncio.to_thread(_build, body, conn, request.app.state.crypto_key)
    target = s.target()
    if target is None:
        raise HTTPException(422, missing(s) or NEEDS_URL)
    ok, message = await try_destination(target, request.app.state.trace_post)
    return {"ok": ok, "message": message}


@router.post("/send", status_code=202)
async def send_tracing(conn: Db, request: Request, _: Admin_) -> dict:
    """Ask the sender for a pass now. Async, so the sender's event is set on its own loop."""
    s = await asyncio.to_thread(load_trace, conn, request.app.state.crypto_key)
    if not s.enabled or s.target() is None:
        raise HTTPException(409, NOT_ON)
    sender = request.app.state.trace_sender
    if not sender.running:
        raise HTTPException(409, NOT_SENDING)
    sender.send_now()
    return {"asked": True}
