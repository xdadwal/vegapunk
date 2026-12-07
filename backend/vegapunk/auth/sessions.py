import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta

from vegapunk.options import Options

# Failed sign-ins that pause sign-in, and for how long.
MAX_FAILURES = 5
LOCKOUT = timedelta(minutes=15)

SESSION_COOKIE = "vegapunk_session"
# How long a session lasts (`sign_in.session_lifetime`) comes from the settings file at each
# request; the defaults when `options` is None.


def _limits(options: Options | None):
    return (options or Options.defaults()).sign_in


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn: sqlite3.Connection, now: datetime, options: Options | None = None) -> str:
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now.isoformat(),))
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token_hash, created_at, expires_at) VALUES (?, ?, ?)",
        (_digest(token), now.isoformat(), (now + _limits(options).session_lifetime).isoformat()),
    )
    return token


def session_is_valid(
    conn: sqlite3.Connection, token: str, now: datetime, options: Options | None = None
) -> bool:
    """Valid until its stored expiry, and only while it is younger than the current session
    lifetime, so shortening the lifetime ends older sign-ins at once."""
    row = conn.execute(
        "SELECT token_hash, created_at, expires_at FROM sessions WHERE token_hash = ?",
        (_digest(token),),
    ).fetchone()
    if row is None or not hmac.compare_digest(row["token_hash"], _digest(token)):
        return False
    lifetime = _limits(options).session_lifetime
    created = datetime.fromisoformat(row["created_at"])
    return datetime.fromisoformat(row["expires_at"]) > now and created + lifetime > now


def count_others(
    conn: sqlite3.Connection, token: str | None, now: datetime, options: Options | None = None
) -> int:
    """Sessions other than `token` that are still valid, by the same rule as
    `session_is_valid`: before their stored expiry and younger than the current lifetime."""
    keep = _digest(token) if token else ""
    lifetime = _limits(options).session_lifetime
    rows = conn.execute(
        "SELECT created_at, expires_at FROM sessions WHERE token_hash != ?", (keep,)
    ).fetchall()
    return sum(
        1
        for r in rows
        if datetime.fromisoformat(r["expires_at"]) > now
        and datetime.fromisoformat(r["created_at"]) + lifetime > now
    )


def expires_at(
    conn: sqlite3.Connection, token: str, options: Options | None = None
) -> datetime | None:
    """When this session ends: its stored expiry, or sooner if the lifetime was shortened."""
    row = conn.execute(
        "SELECT created_at, expires_at FROM sessions WHERE token_hash = ?", (_digest(token),)
    ).fetchone()
    if row is None:
        return None
    by_lifetime = datetime.fromisoformat(row["created_at"]) + _limits(options).session_lifetime
    return min(datetime.fromisoformat(row["expires_at"]), by_lifetime)


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_digest(token),))


def delete_all_sessions(conn: sqlite3.Connection, *, except_token: str | None = None) -> None:
    keep = _digest(except_token) if except_token else ""
    conn.execute("DELETE FROM sessions WHERE token_hash != ?", (keep,))


def record_failure(conn: sqlite3.Connection, now: datetime, options: Options | None = None) -> None:
    lockout = LOCKOUT
    conn.execute(
        "DELETE FROM sign_in_failures WHERE failed_at <= ?", ((now - lockout).isoformat(),)
    )
    conn.execute("INSERT INTO sign_in_failures (failed_at) VALUES (?)", (now.isoformat(),))


def clear_failures(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM sign_in_failures")


def locked_until(
    conn: sqlite3.Connection, now: datetime, options: Options | None = None
) -> datetime | None:
    rows = conn.execute(
        "SELECT failed_at FROM sign_in_failures WHERE failed_at > ? "
        "ORDER BY failed_at DESC LIMIT ?",
        ((now - LOCKOUT).isoformat(), MAX_FAILURES),
    ).fetchall()
    if len(rows) < MAX_FAILURES:
        return None
    return datetime.fromisoformat(rows[-1]["failed_at"]) + LOCKOUT
