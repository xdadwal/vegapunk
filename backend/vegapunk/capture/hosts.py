"""Which host captured data belongs to.

There is one host today, the one Vegapunk runs on. Captured data, storage and the API name
their host all the same, so adding a second one later changes who captures, not how it is
stored or read.
"""

import re
import sqlite3

LOCAL_HOST_ID = 1
LOCAL_HOST_KEY = "local"

# A host's key is what URLs use for it: short, lower case, and never a path.
KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def host_by_key(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """The host with this key, or None if the key is malformed or unknown."""
    if not KEY.match(key):
        return None
    return conn.execute("SELECT * FROM hosts WHERE key = ?", (key,)).fetchone()


def list_hosts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM hosts ORDER BY id").fetchall()
