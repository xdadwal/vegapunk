"""The trace export settings and the last send: one row in `trace_settings` (migration 0038).

The Langfuse secret key and the OTLP headers (a JSON object of name to value, as a whole)
are encrypted with `crypto.py`; nothing here returns them but `load_trace`, for the sender
and the Test button. Payloads give a hint of each (`key_hint`), never the value.
"""

import base64
import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from logpose import Tracing

from vegapunk.ai.redact import REDACTED, redact
from vegapunk.crypto import CryptoError, decrypt, encrypt, key_hint
from vegapunk.db import transaction
from vegapunk.timefmt import z

log = logging.getLogger(__name__)

DESTINATIONS = ("langfuse", "otlp")
REGIONS = {"eu": "https://cloud.langfuse.com", "us": "https://us.cloud.langfuse.com"}
LANGFUSE_REGIONS = ("eu", "us", "self")
LANGFUSE_PATH = "/api/public/otel/v1/traces"
INTERVALS = (1, 5, 15, 60)  # minutes between sends
SERVICE_NAME = "vegapunk"

MAX_URL = 2000
MAX_HEADERS = 10
MAX_HEADER_VALUE = 4096
MAX_KEY = 200
MAX_ERROR = 300  # characters of a send's error kept and shown
FORBIDDEN_HEADERS = frozenset({"content-type", "content-length", "host"})
# Hop-by-hop and transport headers: set by hand they break the request, or the HTTP client
# refuses it, and the send fails with no useful reason.
TRANSPORT_HEADERS = frozenset(
    {"transfer-encoding", "connection", "content-encoding", "expect", "keep-alive"}
    | {"upgrade", "te", "trailer"}
)
_HEADER_NAME = re.compile(r"[A-Za-z0-9-]{1,64}")

BAD_URL = "{what} must start with http:// or https://, name a host, and have no user, query or #."
BAD_HEADER_NAME = "A header name has letters, digits and dashes only, at most 64."
FORBIDDEN_HEADER = "Vegapunk sets {name} itself."
TRANSPORT_HEADER = "{name} controls how the request is carried, so it can't be set here."
BAD_HEADER_VALUE = (
    "A header value is one line of at most 4,096 plain ASCII characters (letters, digits, "
    "spaces and punctuation)."
)
BAD_KEY = "The {what} is one line of at most 200 plain ASCII characters."
TOO_MANY_HEADERS = f"At most {MAX_HEADERS} headers."
SAME_HEADER = "Each header name once."


@dataclass(frozen=True)
class Destination:
    """Where traces go: the full OTLP/HTTP traces URL and the headers sent with it."""

    endpoint: str
    headers: dict[str, str] = field(repr=False)

    @property
    def name(self) -> str:
        """The cursor's name in each database: a new destination starts its own cursor."""
        return "vp-" + hashlib.sha256(self.endpoint.encode()).hexdigest()[:16]

    @property
    def host(self) -> str:
        return urlsplit(self.endpoint).hostname or ""


@dataclass(frozen=True)
class TraceSettings:
    enabled: bool = False
    destination: str = "langfuse"
    langfuse_region: str = "eu"
    langfuse_url: str | None = None
    public_key: str | None = None
    secret_key: str | None = field(default=None, repr=False)
    otlp_url: str | None = None
    otlp_headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    capture_content: bool = True
    interval_minutes: int = 5
    # The endpoint each secret was saved for: a saved secret is only ever sent there, as the
    # AI key is only used with the base URL it was saved for.
    secret_for: str | None = None
    headers_for: str | None = None

    def langfuse_base(self) -> str | None:
        if self.langfuse_region == "self":
            return self.langfuse_url.rstrip("/") if self.langfuse_url else None
        return REGIONS.get(self.langfuse_region)

    def langfuse_endpoint(self) -> str | None:
        base = self.langfuse_base()
        return base + LANGFUSE_PATH if base else None

    @property
    def secret_moved(self) -> bool:
        """A secret key is saved, but for another Langfuse address than the one set now."""
        return bool(self.secret_key) and self.secret_for != self.langfuse_endpoint()

    @property
    def headers_moved(self) -> bool:
        """Header values are saved, but for another traces URL than the one set now."""
        return bool(self.otlp_headers) and self.headers_for != self.otlp_url

    def target(self) -> Destination | None:
        """The endpoint and headers, or None while something it needs is missing, or a saved
        secret belongs to another endpoint."""
        if self.destination == "langfuse":
            endpoint = self.langfuse_endpoint()
            if not endpoint or not self.public_key or not self.secret_key or self.secret_moved:
                return None
            pair = f"{self.public_key}:{self.secret_key}".encode()
            auth = "Basic " + base64.b64encode(pair).decode()
            return Destination(endpoint, {"Authorization": auth})
        if not self.otlp_url or self.headers_moved:
            return None
        return Destination(self.otlp_url, dict(self.otlp_headers))

    def secrets(self) -> tuple[str, ...]:
        """Every value to keep out of what is shown: the secret key, each header value and
        its part after a scheme word ("Bearer <token>"), and the Basic value made from the
        keys, whatever address they are saved for."""
        values = [v for _, v in self.otlp_headers]
        if self.public_key and self.secret_key:
            pair = f"{self.public_key}:{self.secret_key}".encode()
            values.append("Basic " + base64.b64encode(pair).decode())
        found = [self.secret_key or ""]
        for value in values:
            found += [value, *value.split(" ", 1)[1:]]
        return tuple(s for s in dict.fromkeys(found) if s)


def scrub(text: str, secrets: tuple[str, ...]) -> str:
    """One line of error text that is safe to show: every secret removed by value, anything
    else that looks secret redacted, cut short."""
    for secret in sorted(secrets, key=len, reverse=True):
        if len(secret) >= 4:
            text = text.replace(secret, REDACTED)
    line = " ".join(redact(text).split())
    return "".join(c for c in line if c.isprintable())[:MAX_ERROR]


# ---- checks
def clean_url(text: str | None, what: str) -> str | None:
    """A plain http(s) URL, None for empty, or ValueError. No user info (credentials go in
    headers), no query (logged by HTTP clients) and no fragment."""
    url = (text or "").strip()
    if not url:
        return None
    bad = ValueError(BAD_URL.format(what=what))
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise bad from None
    if (
        len(url) > MAX_URL
        or not url.isprintable()
        or " " in url
        or parts.scheme.lower() not in ("http", "https")
        or not host
        or parts.username is not None
        or "@" in parts.netloc
        or "?" in url
        or "#" in url
    ):
        raise bad
    return url


def _ascii(text: str) -> bool:
    """Visible ASCII and spaces only: what an HTTP header value may hold (RFC 9110), so a
    value is never refused by the HTTP client after it was saved."""
    return all(" " <= c <= "~" for c in text)


def clean_key(text: str | None, what: str, *, colon: bool = True) -> str | None:
    """A key, None for empty, or ValueError. `colon` False refuses `:` (a public key is the
    user part of Basic auth, which ends at the first colon)."""
    key = (text or "").strip()
    if not key:
        return None
    if len(key) > MAX_KEY or not _ascii(key) or (not colon and ":" in key):
        raise ValueError(BAD_KEY.format(what=what))
    return key


def clean_header_name(name: str) -> str:
    name = name.strip()
    if not _HEADER_NAME.fullmatch(name):
        raise ValueError(BAD_HEADER_NAME)
    if name.lower() in FORBIDDEN_HEADERS:
        raise ValueError(FORBIDDEN_HEADER.format(name=name))
    if name.lower() in TRANSPORT_HEADERS or name.lower().startswith("proxy-"):
        raise ValueError(TRANSPORT_HEADER.format(name=name))
    return name


def clean_header_value(value: str) -> str:
    value = value.strip()
    if not value or len(value) > MAX_HEADER_VALUE or not _ascii(value):
        raise ValueError(BAD_HEADER_VALUE)
    return value


# ---- the row
_COLUMNS = (
    "enabled, destination, langfuse_region, langfuse_url, public_key, secret_key, otlp_url, "
    "otlp_headers, capture_content, interval_minutes, secret_for, headers_for"
)


def _decrypted(crypto_key: bytes, value: str | None) -> str | None:
    if not value:
        return None
    try:
        return decrypt(crypto_key, value)
    except CryptoError:
        return None  # unreadable (the key file changed): as if not saved


def _headers(text: str | None) -> tuple[tuple[str, str], ...]:
    try:
        found = json.loads(text) if text else {}
    except ValueError:
        return ()
    if not isinstance(found, dict):
        return ()
    return tuple((k, v) for k, v in found.items() if isinstance(k, str) and isinstance(v, str))


def load_trace(conn: sqlite3.Connection, crypto_key: bytes) -> TraceSettings:
    row = conn.execute(f"SELECT {_COLUMNS} FROM trace_settings WHERE id = 1").fetchone()
    if row is None:
        return TraceSettings()
    return TraceSettings(
        enabled=bool(row["enabled"]),
        destination=row["destination"],
        langfuse_region=row["langfuse_region"],
        langfuse_url=row["langfuse_url"],
        public_key=row["public_key"],
        secret_key=_decrypted(crypto_key, row["secret_key"]),
        otlp_url=row["otlp_url"],
        otlp_headers=_headers(_decrypted(crypto_key, row["otlp_headers"])),
        capture_content=bool(row["capture_content"]),
        interval_minutes=row["interval_minutes"],
        secret_for=row["secret_for"],
        headers_for=row["headers_for"],
    )


def save_trace(conn: sqlite3.Connection, crypto_key: bytes, s: TraceSettings) -> None:
    headers = json.dumps(dict(s.otlp_headers)) if s.otlp_headers else None
    values = (
        int(s.enabled),
        s.destination,
        s.langfuse_region,
        s.langfuse_url,
        s.public_key,
        encrypt(crypto_key, s.secret_key) if s.secret_key else None,
        s.otlp_url,
        encrypt(crypto_key, headers) if headers else None,
        int(s.capture_content),
        s.interval_minutes,
        s.secret_for if s.secret_key else None,
        s.headers_for if s.otlp_headers else None,
    )
    names = [c.strip() for c in _COLUMNS.split(",")]
    with transaction(conn):
        conn.execute(
            f"INSERT INTO trace_settings (id, {_COLUMNS}) VALUES (1, {', '.join('?' * 12)}) "
            "ON CONFLICT (id) DO UPDATE SET " + ", ".join(f"{n} = excluded.{n}" for n in names),
            values,
        )


def load_tracing(conn: sqlite3.Connection) -> Tracing | None:
    """What a run records while trace export is on, else None. Read at each run's start."""
    row = conn.execute(
        "SELECT enabled, capture_content FROM trace_settings WHERE id = 1"
    ).fetchone()
    if row is None or not row["enabled"]:
        return None
    return Tracing(capture_content=bool(row["capture_content"]), service_name=SERVICE_NAME)


def run_tracing(conn: sqlite3.Connection) -> Tracing | None:
    """`load_tracing` for a run about to start: a failure to read it is logged by type and
    the run goes on untraced, so tracing never stops a run."""
    try:
        return load_tracing(conn)
    except Exception as exc:
        log.warning("Could not read the trace settings: %s", type(exc).__name__)
        return None


def record_pass(
    conn: sqlite3.Connection,
    at: datetime,
    *,
    sent: int,
    dropped: int,
    caught_up: bool,
    error: str | None,
) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE trace_settings SET last_at = ?, last_sent = ?, last_dropped = ?, "
            "last_caught_up = ?, last_error = ? WHERE id = 1",
            (at.isoformat(), sent, dropped, int(caught_up), error),
        )


def last_pass(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT last_at, last_sent, last_dropped, last_caught_up, last_error "
        "FROM trace_settings WHERE id = 1"
    ).fetchone()
    if row is None or row["last_at"] is None:
        return None
    return {
        "at": z(row["last_at"]),
        "sent": row["last_sent"] or 0,
        "dropped": row["last_dropped"] or 0,
        "caught_up": bool(row["last_caught_up"]),
        "error": row["last_error"],
    }


def _shown_pass(conn: sqlite3.Connection, s: TraceSettings) -> dict | None:
    """The last pass, its error scrubbed again with the secrets saved now (it was scrubbed
    when recorded, with the secrets of then)."""
    passed = last_pass(conn)
    if passed is not None and passed["error"]:
        passed["error"] = scrub(passed["error"], s.secrets())
    return passed


def trace_payload(conn: sqlite3.Connection, crypto_key: bytes) -> dict:
    """The settings for the page: everything but secrets, each secret as a hint."""
    s = load_trace(conn, crypto_key)
    return {
        "enabled": s.enabled,
        "destination": s.destination,
        "langfuse_region": s.langfuse_region,
        "langfuse_url": s.langfuse_url,
        "public_key": s.public_key,
        "secret_set": bool(s.secret_key),
        "secret_hint": key_hint(s.secret_key) if s.secret_key else None,
        # Saved for another address than the one set now: it must be typed again.
        "secret_moved": s.secret_moved,
        "headers_moved": s.headers_moved,
        "otlp_url": s.otlp_url,
        "otlp_headers": [{"name": n, "hint": key_hint(v)} for n, v in s.otlp_headers],
        "capture_content": s.capture_content,
        "interval_minutes": s.interval_minutes,
        "configured": s.target() is not None,
        "last_pass": _shown_pass(conn, s),
    }


def trace_summary(conn: sqlite3.Connection, crypto_key: bytes) -> dict:
    """What MCP's `get_settings` says of trace export: no key, header or path."""
    s = load_trace(conn, crypto_key)
    target = s.target()
    return {
        "enabled": s.enabled,
        "destination": s.destination,
        "host": target.host if target is not None else None,
        "content": s.capture_content,
        "interval_minutes": s.interval_minutes,
        "last_pass": _shown_pass(conn, s),
    }
