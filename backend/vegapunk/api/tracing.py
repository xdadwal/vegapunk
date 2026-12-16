"""Trace export settings: `GET`/`PUT /api/settings/tracing`, the Test button and Send now."""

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
NOT_ON = "Trace export is off or not set up: turn it on and save first."


class HeaderIn(BaseModel):
    name: str
    value: str | None = None  # None keeps the saved value


class TraceIn(BaseModel):
    enabled: StrictBool = False
    destination: Literal["langfuse", "otlp"] = "langfuse"
    langfuse_region: Literal["eu", "us", "self"] = "eu"
    langfuse_url: str | None = None
    public_key: str | None = None
    secret_key: str | None = None  # left out or None keeps the saved one; "" clears it
    otlp_url: str | None = None
    otlp_headers: list[HeaderIn] = []
    capture_content: StrictBool = True
    interval_minutes: Literal[1, 5, 15, 60] = 5


def settings_from(body: TraceIn, saved: TraceSettings) -> TraceSettings:
    """The settings `body` asks for, saved secrets filling what it leaves out. ValueError
    with a sentence for the page when something is wrong."""
    secret = (
        saved.secret_key if body.secret_key is None else clean_key(body.secret_key, "secret key")
    )
    if len(body.otlp_headers) > MAX_HEADERS:
        raise ValueError(TOO_MANY_HEADERS)
    known = {name.lower(): value for name, value in saved.otlp_headers}
    headers: list[tuple[str, str]] = []
    for item in body.otlp_headers:
        name = clean_header_name(item.name)
        if item.value is None:
            value = known.get(name.lower())
            if value is None:
                raise ValueError(NEEDS_VALUE.format(name=name))
        else:
            value = clean_header_value(item.value)
        headers.append((name, value))
    if len({n.lower() for n, _ in headers}) != len(headers):
        raise ValueError(SAME_HEADER)
    return TraceSettings(
        enabled=body.enabled,
        destination=body.destination,
        langfuse_region=body.langfuse_region,
        langfuse_url=clean_url(body.langfuse_url, "The Langfuse address"),
        public_key=clean_key(body.public_key, "public key"),
        secret_key=secret,
        otlp_url=clean_url(body.otlp_url, "The traces URL"),
        otlp_headers=tuple(headers),
        capture_content=body.capture_content,
        interval_minutes=body.interval_minutes,
    )


def missing(s: TraceSettings) -> str | None:
    """What the destination still needs, or None when it is complete."""
    if s.destination == "otlp":
        return None if s.otlp_url else NEEDS_URL
    if s.langfuse_region == "self" and not s.langfuse_url:
        return NEEDS_LANGFUSE
    return None if s.public_key and s.secret_key else NEEDS_KEYS


def _build(body: TraceIn, conn, request: Request) -> TraceSettings:
    try:
        return settings_from(body, load_trace(conn, request.app.state.crypto_key))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("")
def get_tracing(conn: Db, request: Request, _: Admin_) -> dict:
    return trace_payload(conn, request.app.state.crypto_key)


@router.put("")
def put_tracing(body: TraceIn, conn: Db, request: Request, _: Admin_) -> dict:
    s = _build(body, conn, request)
    need = missing(s)
    if s.enabled and need is not None:
        raise HTTPException(422, f"{need[:-1]} to turn trace export on.")
    save_trace(conn, request.app.state.crypto_key, s)
    return trace_payload(conn, request.app.state.crypto_key)


@router.post("/test")
def test_tracing(body: TraceIn, conn: Db, request: Request, _: Admin_) -> dict:
    s = _build(body, conn, request)
    target = s.target()
    if target is None:
        raise HTTPException(422, missing(s) or NEEDS_URL)
    ok, message = try_destination(target, request.app.state.trace_post)
    return {"ok": ok, "message": message}


@router.post("/send", status_code=202)
def send_tracing(conn: Db, request: Request, _: Admin_) -> dict:
    s = load_trace(conn, request.app.state.crypto_key)
    if not s.enabled or s.target() is None:
        raise HTTPException(409, NOT_ON)
    request.app.state.trace_sender.send_now()
    return {"asked": True}
