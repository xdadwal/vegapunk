"""The web search settings: one row in `web_settings` (migration 0036)."""

import json
import re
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


# Host names so common they name the software, not this host: searching for them, or
# reading their documentation, gives nothing away (2026-12-13).
GENERIC_NAMES = frozenset(
    {"localhost", "ubuntu", "debian", "fedora", "alpine", "arch", "nixos", "raspberrypi"}
    | {"truenas", "unraid", "proxmox", "docker-desktop", "homeassistant", "openmediavault"}
)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE)


def _dotted_host(name: str) -> bool:
    labels = name.rstrip(".").split(".")
    return len(labels) >= 2 and all(_LABEL.fullmatch(label) for label in labels)


def image_name(image: str) -> str:
    """The last part of an image's repository, without tag or digest:
    `ghcr.io/searxng/searxng:2024.1` gives `searxng`."""
    repo = image.split("@", 1)[0].rsplit("/", 1)[-1]
    return repo.split(":", 1)[0]


def software_names(conn: sqlite3.Connection) -> set[str]:
    """Names that are the software's own, in lower case: the generic host names, and each
    current container's name and its image's name."""
    found = set(GENERIC_NAMES)
    for row in conn.execute("SELECT name, image FROM containers WHERE removed_at IS NULL"):
        found.add((row["name"] or "").lower())
        found.add(image_name(row["image"] or "").lower())
    found.discard("")
    return found


def identity_names(conn: sqlite3.Connection, searxng_host: str = "") -> tuple[str, ...]:
    """The names that identify this host, to keep out of searches and links: the name it
    reports, the name the administrator gave it, the first label of either when it is a
    dotted host name (`ohara.lan` gives `ohara`), and the SearXNG address's host when it
    is dotted (a bare Docker service name such as `searxng` identifies nobody). A name
    that is also a current container's or its image's, or a common default such as
    `ubuntu`, is left out: it names the software, which the agent must be able to look up."""
    row = conn.execute("SELECT hostname, name FROM hosts WHERE id = 1").fetchone()
    found: list[str] = []
    for value in (row["hostname"], row["name"]) if row else ():
        name = (value or "").strip()
        if not name:
            continue
        found.append(name)
        if _dotted_host(name):
            found.append(name.split(".", 1)[0])
    searxng_host = searxng_host.strip().lower()
    if _dotted_host(searxng_host):
        found.append(searxng_host)
    software = software_names(conn)
    return tuple(dict.fromkeys(n for n in found if n.lower() not in software))


def web_payload(conn: sqlite3.Connection) -> dict:
    s = load_web(conn)
    return {
        "enabled": s.enabled,
        "searxng_url": s.searxng_url,
        "trusted_sites": list(s.trusted_sites),
    }
