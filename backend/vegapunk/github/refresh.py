"""Keeping what is known about linked repositories fresh, a few at a time."""

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from vegapunk.db import connect
from vegapunk.github import store
from vegapunk.github.client import GitHub, GitHubError
from vegapunk.options import Options, OptionStore
from vegapunk.options import current as current_options

# Repositories checked in one pass, so a long list never bursts at GitHub.
PER_TICK = 10

log = logging.getLogger(__name__)

# How often each repository is checked (`github.refresh_every`) and how many are checked in
# one pass (`PER_TICK`, so a long list never bursts at GitHub) are read at each pass.
TICK_SECONDS = 600


def check_repo(conn: sqlite3.Connection, client: GitHub, repo: dict, now: datetime) -> None:
    """Read a repository and its latest release from GitHub and record the result. An error
    is recorded too, and never raised."""
    try:
        info = client.repo(repo["owner"], repo["name"])
        release = client.latest_release(repo["owner"], repo["name"])
    except GitHubError as exc:
        store.save_check(conn, repo["id"], now, error=str(exc))
        return
    store.save_check(conn, repo["id"], now, info=info, release=release)


def check_due(
    db_path: Path,
    crypto_key: bytes,
    make_github: Callable[[str | None], GitHub],
    now: datetime,
    options: Options | None = None,
) -> int:
    """Check the repositories not checked for `github.refresh_every`, oldest first, at most
    `PER_TICK` of them (the defaults when `options` is None). Returns how many."""
    limits = (options or Options.defaults()).github
    conn = connect(db_path)
    try:
        cutoff = (now - limits.refresh_every).isoformat()
        due = conn.execute(
            "SELECT id FROM github_repos WHERE checked_at IS NULL OR checked_at < ? "
            "ORDER BY checked_at IS NOT NULL, checked_at LIMIT ?",
            (cutoff, PER_TICK),
        ).fetchall()
        if not due:
            return 0
        client = make_github(store.load_token(conn, crypto_key))
        try:
            for row in due:
                repo = store.get_repo(conn, row["id"])
                if repo is not None:
                    check_repo(conn, client, repo, now)
        finally:
            client.close()
        return len(due)
    finally:
        conn.close()


class Refresher:
    """One background task that keeps linked repositories checked."""

    def __init__(
        self,
        db_path: Path,
        crypto_key: bytes,
        make_github: Callable[[str | None], GitHub],
        options: OptionStore | None = None,
    ) -> None:
        self._args = (db_path, crypto_key, make_github)
        self._options = options
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait([self._task])

    def _check(self, now: datetime) -> int:
        # In the worker thread: reading the settings file may stat or read it.
        return check_due(*self._args, now, current_options(self._options))

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self._check, datetime.now(UTC))
            except Exception:
                log.exception("Checking linked repositories failed")
            await asyncio.sleep(TICK_SECONDS)
