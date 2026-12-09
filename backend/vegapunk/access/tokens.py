"""Access tokens: made on Settings > Access, shown once, stored only as a hash.

A token is `vp_` and 32 random bytes (URL-safe base64), so its SHA-256 alone identifies it:
there is nothing to salt and no secret to compare in constant time (the lookup is by hash).
The plain token is never stored, logged or returned after the request that made it.
"""

import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta

from vegapunk.db import transaction
from vegapunk.timefmt import z

PREFIX = "vp_"
MAX_TOKENS = 10  # tokens that still work (not revoked, not expired) at one time
MAX_NAME = 60
RECENT_USES = 10  # uses listed on the Access tab
USES_PER_MINUTE = 60  # use-log rows per token per minute; calls past it go unlogged
# The scopes a token may carry. Only `read` today; writing comes later as new scopes.
SCOPES: tuple[str, ...] = ("read",)
READ = "read"
EXPIRIES: dict[str, timedelta | None] = {
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
    "none": None,
}


class TooMany(Exception):
    """MAX_TOKENS tokens already work."""


def clean_name(text: str) -> str:
    """One printable line of 1 to MAX_NAME characters. Raises ValueError."""
    name = (text or "").strip()
    if not name:
        raise ValueError("Give the token a name.")
    if len(name) > MAX_NAME:
        raise ValueError(f"A name can be up to {MAX_NAME} characters.")
    if not name.isprintable():
        raise ValueError("A name must be one line, with no control characters.")
    return name


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _working(now: datetime) -> tuple[str, tuple]:
    return "revoked_at IS NULL AND (expires_at IS NULL OR expires_at > ?)", (z(now),)


def create(conn: sqlite3.Connection, name: str, expires: str, now: datetime) -> tuple[str, int]:
    """Make a token with the `read` scope; returns (the token, its id). The token is the only
    copy: it is not stored. Raises ValueError for a bad name or expiry, TooMany at the limit."""
    name = clean_name(name)
    if expires not in EXPIRIES:
        raise ValueError("Choose 30 days, 90 days or no expiry.")
    lasts = EXPIRIES[expires]
    token = PREFIX + secrets.token_urlsafe(32)
    where, args = _working(now)
    with transaction(conn):
        count = conn.execute(f"SELECT count(*) FROM access_tokens WHERE {where}", args).fetchone()[
            0
        ]
        if count >= MAX_TOKENS:
            raise TooMany
        cur = conn.execute(
            "INSERT INTO access_tokens (name, token_hash, scopes, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, digest(token), READ, z(now), z(now + lasts) if lasts else None),
        )
    return token, int(cur.lastrowid)  # type: ignore[arg-type]


def lookup(conn: sqlite3.Connection, token: str, now: datetime) -> dict | None:
    """The working token this is ({id, name, scopes}), or None when it is unknown, revoked or
    expired. Anything not shaped like a token is never looked up."""
    if not token.startswith(PREFIX) or len(token) > 100:
        return None
    where, args = _working(now)
    row = conn.execute(
        f"SELECT id, name, scopes FROM access_tokens WHERE token_hash = ? AND {where}",
        (digest(token), *args),
    ).fetchone()
    if row is None:
        return None
    return {"id": row["id"], "name": row["name"], "scopes": frozenset(row["scopes"].split())}


def works(conn: sqlite3.Connection, token_id: int, now: datetime) -> bool:
    """Whether the token still works (it may have been revoked since the request came in)."""
    where, args = _working(now)
    row = conn.execute(f"SELECT 1 FROM access_tokens WHERE id = ? AND {where}", (token_id, *args))
    return row.fetchone() is not None


def record_use(conn: sqlite3.Connection, token_id: int, tool: str, now: datetime) -> None:
    """One tool call, in one write: a row in the use log, unless the token already logged
    USES_PER_MINUTE calls in the last minute, and `last_used_at`, at most once a minute."""
    minute_ago = z(now - timedelta(minutes=1))
    with transaction(conn):
        conn.execute(
            "INSERT INTO access_token_uses (token_id, tool, at) SELECT ?, ?, ? WHERE ("
            "SELECT count(*) FROM access_token_uses WHERE token_id = ? AND at > ?) < ?",
            (token_id, tool[:100], z(now), token_id, minute_ago, USES_PER_MINUTE),
        )
        conn.execute(
            "UPDATE access_tokens SET last_used_at = ? "
            "WHERE id = ? AND (last_used_at IS NULL OR last_used_at <= ?)",
            (z(now), token_id, minute_ago),
        )


def revoke(conn: sqlite3.Connection, token_id: int, now: datetime) -> bool:
    """False when there is no such token or it was revoked already."""
    with transaction(conn):
        cur = conn.execute(
            "UPDATE access_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (z(now), token_id),
        )
        return cur.rowcount == 1


def _item(row: sqlite3.Row, now: datetime) -> dict:
    expires = row["expires_at"]
    return {
        "id": row["id"],
        "name": row["name"],
        "scopes": row["scopes"].split(),
        "created_at": row["created_at"],
        "expires_at": expires,
        "expired": expires is not None and expires <= z(now),
        "last_used_at": row["last_used_at"],
    }


def list_tokens(conn: sqlite3.Connection, now: datetime) -> list[dict]:
    """The tokens not revoked, newest first; expired ones are listed (and say so) until
    revoked or pruned. Never the hash."""
    rows = conn.execute(
        "SELECT id, name, scopes, created_at, expires_at, last_used_at FROM access_tokens "
        "WHERE revoked_at IS NULL ORDER BY created_at DESC, id DESC"
    ).fetchall()
    return [_item(r, now) for r in rows]


def recent_uses(conn: sqlite3.Connection, limit: int = RECENT_USES) -> list[dict]:
    rows = conn.execute(
        "SELECT u.tool, u.at, t.id AS token_id, t.name AS token_name FROM access_token_uses u "
        "JOIN access_tokens t ON t.id = u.token_id ORDER BY u.at DESC, u.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def prune(conn: sqlite3.Connection, before: datetime) -> None:
    """Uses older than `before`, and tokens revoked or expired before it (their uses go with
    them). Run inside the caller's transaction."""
    cutoff = z(before)
    conn.execute("DELETE FROM access_token_uses WHERE at < ?", (cutoff,))
    conn.execute(
        "DELETE FROM access_tokens WHERE revoked_at < ? OR expires_at < ?", (cutoff, cutoff)
    )
