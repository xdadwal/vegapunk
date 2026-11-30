"""How the agent's tools reach a container's linked repository, and no other."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from vegapunk.api.payloads import NAME
from vegapunk.api.queries import container_row_by_name
from vegapunk.db import connect
from vegapunk.github import store
from vegapunk.github.client import GitHub


class NoRepo(Exception):
    """This container has no linked repository. The message says so, for the agent."""


@dataclass(frozen=True)
class RepoAccess:
    """Opens the repository linked to a container. A tool gives a container's name, never a
    repository's: the agent can read what the administrator linked and nothing else."""

    db_path: Path
    crypto_key: bytes = field(repr=False)
    make_github: Callable[[str | None], GitHub] = GitHub

    @contextmanager
    def open(self, container: str):
        """Yields (the linked repository with how it was chosen, a client). Raises NoRepo."""
        conn = connect(self.db_path)
        try:
            found = container_row_by_name(conn, container) if NAME.match(str(container)) else None
            if found is None:
                raise NoRepo(f"No container named {str(container)[:80]}.")
            link = store.link_for(conn, found[0]["name"], found[0]["image"])
            token = store.load_token(conn, self.crypto_key)
        finally:
            conn.close()
        if link["repo"] is None:
            raise NoRepo(f"No GitHub repository is linked to {found[0]['name']}.")
        client = self.make_github(token)
        try:
            yield {**link["repo"], "mode": link["mode"]}, client
        finally:
            client.close()
