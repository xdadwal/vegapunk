"""Which host captured data belongs to.

There is one host today, the one Vegapunk runs on. Captured metrics, containers and capture
status are stored and read by host, so a second host would not need those rewritten. Findings,
investigations, restarts, conversations, the watch rules and the agent's tools are not keyed by
host yet (see "Hosts" in AGENTS.md).
"""

import re
import sqlite3

from vegapunk.db import transaction

LOCAL_HOST_ID = 1
LOCAL_HOST_KEY = "local"

# A host's key is what URLs use for it: short, lower case, and never a path.
KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def host_by_key(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """The host with this key, or None if the key is malformed or unknown."""
    if not KEY.match(key):
        return None
    return conn.execute("SELECT * FROM hosts WHERE key = ?", (key,)).fetchone()


NAME_LENGTH = 60


def clean_name(value: str | None) -> str | None:
    """A name for a host as the administrator typed it: one printable line of at most
    NAME_LENGTH characters, or None for "use the host's own name". Raises ValueError."""
    name = " ".join((value or "").split())
    if not name:
        return None
    if len(name) > NAME_LENGTH:
        raise ValueError(f"A host's name can be up to {NAME_LENGTH} characters.")
    if not name.isprintable():
        raise ValueError("A host's name can't contain control characters.")
    return name


def rename_host(conn: sqlite3.Connection, host_id: int, name: str | None) -> None:
    """Set (or with None, clear) the name shown for a host. `name` must be clean."""
    with transaction(conn):
        conn.execute("UPDATE hosts SET name = ? WHERE id = ?", (name, host_id))


def shown_name(row: sqlite3.Row | None) -> str | None:
    """What a host is called on screen: the administrator's name for it, else its own."""
    if row is None:
        return None
    return row["name"] or row["hostname"]


def list_hosts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM hosts ORDER BY id").fetchall()
