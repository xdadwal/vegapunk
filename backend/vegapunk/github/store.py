"""Linked repositories, the optional token, and which repository a container goes with."""

import json
import re
import sqlite3
from datetime import datetime

from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.crypto import CryptoError, decrypt, encrypt, key_hint
from vegapunk.db import transaction
from vegapunk.github.client import NAME, OWNER
from vegapunk.timefmt import z

MAX_REPOS = 50
MAX_TOKEN = 300
TEXT_CAP = 300  # a description, a release name
_URL = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?/?$", re.I)


def parse_repo(text: str) -> tuple[str, str]:
    """`owner/name` or a github.com URL, as (owner, name). Raises ValueError."""
    value = (text or "").strip()
    found = _URL.match(value)
    owner, _, name = (found.group(1), "/", found.group(2)) if found else value.partition("/")
    if not (OWNER.match(owner) and NAME.match(name)):
        raise ValueError("Enter a repository as owner/name, or its github.com address.")
    return owner, name


def _short(value) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split())
    return text[:TEXT_CAP] or None


# ---- the token
def save_token(conn: sqlite3.Connection, crypto_key: bytes, token: str | None) -> None:
    """Keep (or with None, forget) the GitHub token. Raises ValueError for one that cannot
    be a token."""
    if token is not None:
        token = token.strip()
        if not token or len(token) > MAX_TOKEN or any(c.isspace() or ord(c) < 33 for c in token):
            raise ValueError("That isn't a GitHub token.")
    encrypted = encrypt(crypto_key, token) if token else None
    hint = key_hint(token) if token else None
    with transaction(conn):
        conn.execute(
            "INSERT INTO github_settings (id, token_encrypted, token_hint) VALUES (1, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET token_encrypted = excluded.token_encrypted, "
            "token_hint = excluded.token_hint",
            (encrypted, hint),
        )


def load_token(conn: sqlite3.Connection, crypto_key: bytes) -> str | None:
    """The token, or None when there is none or it can no longer be read."""
    row = conn.execute("SELECT token_encrypted FROM github_settings WHERE id = 1").fetchone()
    if row is None or row["token_encrypted"] is None:
        return None
    try:
        return decrypt(crypto_key, row["token_encrypted"])
    except CryptoError:
        return None


def token_state(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT token_encrypted, token_hint FROM github_settings").fetchone()
    saved = row is not None and row["token_encrypted"] is not None
    return {"token_saved": saved, "token_hint": row["token_hint"] if saved else None}


# ---- what the token can read, to pick from
def save_available(conn: sqlite3.Connection, repos: list[dict], now: datetime) -> None:
    rows = [
        {"owner": r["owner"], "name": r["name"], "private": bool(r.get("private"))} for r in repos
    ]
    with transaction(conn):
        conn.execute(
            "INSERT INTO github_available (id, repos, fetched_at) VALUES (1, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET repos = excluded.repos, "
            "fetched_at = excluded.fetched_at",
            (json.dumps(rows), now.isoformat()),
        )


def clear_available(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM github_available")


def available(conn: sqlite3.Connection) -> dict:
    """{"available": the list or None if it was never fetched, "available_fetched_at"}."""
    row = conn.execute("SELECT repos, fetched_at FROM github_available WHERE id = 1").fetchone()
    if row is None:
        return {"available": None, "available_fetched_at": None}
    return {"available": json.loads(row["repos"]), "available_fetched_at": z(row["fetched_at"])}


# ---- the repositories
def _repo(row: sqlite3.Row) -> dict:
    latest = None
    if row["latest_tag"]:
        latest = {
            "tag": row["latest_tag"],
            "name": row["latest_name"],
            "published_at": z(row["latest_at"]),
            "url": row["latest_url"],
        }
    return {
        "id": row["id"],
        "owner": row["owner"],
        "name": row["name"],
        "url": f"https://github.com/{row['owner']}/{row['name']}",
        "description": row["description"],
        "default_branch": row["default_branch"],
        "private": bool(row["private"]),
        "latest": latest,
        "checked_at": z(row["checked_at"]),
        "error": row["error"],
    }


def list_repos(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM github_repos ORDER BY key")
    return [_repo(r) for r in rows]


def get_repo(conn: sqlite3.Connection, repo_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM github_repos WHERE id = ?", (repo_id,)).fetchone()
    return _repo(row) if row else None


def add_repo(conn: sqlite3.Connection, info: dict, now: datetime) -> dict:
    """Add a repository GitHub has just described (`GitHub.repo`). Raises ValueError when it
    is already linked or the list is full."""
    owner, name = info["owner"], info["name"]
    key = f"{owner}/{name}".lower()
    with transaction(conn):
        if conn.execute("SELECT 1 FROM github_repos WHERE key = ?", (key,)).fetchone():
            raise ValueError("That repository is already linked.")
        if conn.execute("SELECT COUNT(*) FROM github_repos").fetchone()[0] >= MAX_REPOS:
            raise ValueError(f"You can link up to {MAX_REPOS} repositories.")
        repo_id = conn.execute(
            "INSERT INTO github_repos (owner, name, key, added_at, description, default_branch, "
            "private) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                owner,
                name,
                key,
                now.isoformat(),
                _short(info.get("description")),
                _short(info.get("default_branch")),
                int(bool(info.get("private"))),
            ),
        ).lastrowid
    found = get_repo(conn, repo_id)
    assert found is not None
    return found


def remove_repo(conn: sqlite3.Connection, repo_id: int) -> bool:
    """Forget a repository. Containers that were set to it go back to automatic."""
    with transaction(conn):
        return conn.execute("DELETE FROM github_repos WHERE id = ?", (repo_id,)).rowcount == 1


def save_check(
    conn: sqlite3.Connection,
    repo_id: int,
    now: datetime,
    *,
    info: dict | None = None,
    release: dict | None = None,
    error: str | None = None,
) -> None:
    """Record what a check of a repository found. On an error, what was known is kept."""
    with transaction(conn):
        if error is not None:
            conn.execute(
                "UPDATE github_repos SET checked_at = ?, error = ? WHERE id = ?",
                (now.isoformat(), error[:TEXT_CAP], repo_id),
            )
            return
        release = release or {}
        info = info or {}
        published = release.get("published_at")
        conn.execute(
            "UPDATE github_repos SET checked_at = ?, error = NULL, description = ?, "
            "default_branch = ?, private = ?, latest_tag = ?, latest_name = ?, latest_at = ?, "
            "latest_url = ? WHERE id = ?",
            (
                now.isoformat(),
                _short(info.get("description")),
                _short(info.get("default_branch")),
                int(bool(info.get("private"))),
                _short(release.get("tag")),
                _short(release.get("name")),
                published if _is_time(published) else None,
                _release_url(release.get("url")),
                repo_id,
            ),
        )


def _is_time(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _release_url(value) -> str | None:
    """A link is only kept if it goes to GitHub: it is shown as something to click."""
    if isinstance(value, str) and value.startswith("https://github.com/") and value.isprintable():
        return value[:500]
    return None


# ---- which repository a container goes with
def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def image_parts(image: str) -> tuple[str, str | None]:
    """An image reference as (path without registry, tag): `ghcr.io/Owner/App:1.2` gives
    (`owner/app`, `1.2`). A digest is not a tag."""
    ref = image.split("@", 1)[0]
    slash = ref.rfind("/")
    colon = ref.rfind(":")
    tag = ref[colon + 1 :] if colon > slash else None
    path = ref[:colon] if colon > slash else ref
    first, _, rest = path.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        path = rest  # the first part was a registry
    return path.lower(), tag or None


def match_repo(container: str, image: str, repos: list[dict]) -> dict | None:
    """The linked repository a container most likely runs, or None. In order: the image is
    `owner/name` (as on ghcr.io); the image's own name is the repository's; the container's
    name is. Names are compared without case or punctuation, and a Compose replica number
    (`-1`) is ignored."""
    path, _ = image_parts(image)
    base = path.rsplit("/", 1)[-1]
    name = re.sub(r"[-_]\d+$", "", container)
    for key in (
        lambda r: f"{r['owner']}/{r['name']}".lower() == path,
        lambda r: _plain(r["name"]) == _plain(base),
        lambda r: _plain(r["name"]) in (_plain(name), _plain(container)),
    ):
        for repo in repos:
            if key(repo):
                return repo
    return None


def set_link(
    conn: sqlite3.Connection,
    container: str,
    mode: str,
    repo_id: int | None = None,
    host_id: int = LOCAL_HOST_ID,
) -> None:
    """Choose a container's repository: `auto` (match it), `none`, or `manual` with
    `repo_id`. Raises ValueError for an unknown mode or repository."""
    with transaction(conn):
        if mode == "auto":
            conn.execute(
                "DELETE FROM container_repos WHERE host_id = ? AND container = ?",
                (host_id, container),
            )
            return
        if mode == "none":
            repo_id = None
        elif mode == "manual":
            known = conn.execute("SELECT 1 FROM github_repos WHERE id = ?", (repo_id,)).fetchone()
            if repo_id is None or known is None:
                raise ValueError("That repository isn't linked.")
        else:
            raise ValueError("Choose automatic, none or a repository.")
        conn.execute(
            "INSERT INTO container_repos (host_id, container, repo_id) VALUES (?, ?, ?) "
            "ON CONFLICT (host_id, container) DO UPDATE SET repo_id = excluded.repo_id",
            (host_id, container, repo_id),
        )


def _version(text: str | None) -> tuple[int, ...] | None:
    """`v1.24.3` or `1.24.3-alpine` as (1, 24, 3). None for anything that is not a version,
    such as `latest`."""
    found = re.match(r"^v?(\d+(?:\.\d+){0,3})(?![\d.])", (text or "").strip(), re.I)
    return tuple(int(p) for p in found.group(1).split(".")) if found else None


def update_state(running: str | None, latest: str | None) -> str:
    """`available` when the latest release is a higher version than the running tag,
    `current` when it is not, `unknown` when either is not a version number."""
    have, newest = _version(running), _version(latest)
    if have is None or newest is None:
        return "unknown"
    width = max(len(have), len(newest))
    pad = lambda v: v + (0,) * (width - len(v))  # noqa: E731
    return "available" if pad(newest) > pad(have) else "current"


def link_for(
    conn: sqlite3.Connection,
    container: str,
    image: str,
    repos: list[dict] | None = None,
    host_id: int = LOCAL_HOST_ID,
) -> dict:
    """A container's repository and how it was chosen: {"mode": auto|manual|none,
    "repo": the repository with `running` (the image's tag) and `update`, or None}."""
    repos = list_repos(conn) if repos is None else repos
    row = conn.execute(
        "SELECT repo_id FROM container_repos WHERE host_id = ? AND container = ?",
        (host_id, container),
    ).fetchone()
    if row is None:
        mode, repo = "auto", match_repo(container, image, repos)
    elif row["repo_id"] is None:
        mode, repo = "none", None
    else:
        mode = "manual"
        repo = next((r for r in repos if r["id"] == row["repo_id"]), None)
    if repo is None:
        return {"mode": mode, "repo": None}
    _, tag = image_parts(image)
    latest = repo["latest"]["tag"] if repo["latest"] else None
    return {"mode": mode, "repo": {**repo, "running": tag, "update": update_state(tag, latest)}}


def link_summary(link: dict) -> dict:
    """What `link_for` found, in the flat form an external reader gets (MCP): the repository's
    `owner/name` (None when there is none), how it was chosen, its latest release tag and the
    update state. Read from what is stored; GitHub is never asked and no token is involved."""
    repo = link["repo"]
    return {
        "repo": f"{repo['owner']}/{repo['name']}" if repo else None,
        "repo_choice": link["mode"],
        "latest_release": repo["latest"]["tag"] if repo and repo["latest"] else None,
        "update": repo["update"] if repo else None,
    }
