"""The web search settings: one row in `web_settings` (migration 0036)."""

import json
import sqlite3
from dataclasses import dataclass

from vegapunk.db import transaction

MAX_SITES = 50


@dataclass(frozen=True)
class WebSettings:
    enabled: bool
    searxng_url: str | None
    trusted_sites: tuple[str, ...]


def load_web(conn: sqlite3.Connection) -> WebSettings:
    row = conn.execute(
        "SELECT enabled, searxng_url, trusted_sites FROM web_settings WHERE id = 1"
    ).fetchone()
    if row is None:
        return WebSettings(False, None, ())
    try:
        sites = json.loads(row["trusted_sites"])
    except ValueError:
        sites = []
    if not isinstance(sites, list):
        sites = []
    return WebSettings(
        bool(row["enabled"]),
        row["searxng_url"] or None,
        tuple(s for s in sites if isinstance(s, str)),
    )


def save_web(conn: sqlite3.Connection, settings: WebSettings) -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO web_settings (id, enabled, searxng_url, trusted_sites) "
            "VALUES (1, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET enabled = excluded.enabled, "
            "searxng_url = excluded.searxng_url, trusted_sites = excluded.trusted_sites",
            (
                int(settings.enabled),
                settings.searxng_url,
                json.dumps(list(settings.trusted_sites)),
            ),
        )


def identity_names(conn: sqlite3.Connection) -> tuple[str, ...]:
    """The local host's names, to keep out of searches: the name it reports, the name the
    administrator gave it, and the first label of a dotted one (`ohara.lan` gives `ohara`)."""
    row = conn.execute("SELECT hostname, name FROM hosts WHERE id = 1").fetchone()
    found: list[str] = []
    for value in (row["hostname"], row["name"]) if row else ():
        name = (value or "").strip()
        if not name:
            continue
        found.append(name)
        first = name.split(".", 1)[0]
        if first:
            found.append(first)
    return tuple(dict.fromkeys(found))


def web_payload(conn: sqlite3.Connection) -> dict:
    s = load_web(conn)
    return {
        "enabled": s.enabled,
        "searxng_url": s.searxng_url,
        "trusted_sites": list(s.trusted_sites),
    }
