"""The only code that talks to GitHub, and it only reads.

Every request is a GET to api.github.com: the host is fixed here, never taken from a
setting or a request, and owner and repository names are checked against GitHub's own rules
before they are put in a path. A test pins the public methods, as for Docker. Errors are
short sentences safe to show people, and never contain the token.
"""

import re
from datetime import UTC, datetime
from typing import Any

import httpx

API = "https://api.github.com"
TIMEOUT_SECONDS = 10
OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
NAME = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}$")


class GitHubError(Exception):
    """GitHub could not be read. The message is safe to show."""


def check_names(owner: str, name: str) -> None:
    if not (isinstance(owner, str) and OWNER.match(owner)):
        raise GitHubError("That isn't a GitHub owner name.")
    if not (isinstance(name, str) and NAME.match(name)):
        raise GitHubError("That isn't a GitHub repository name.")


class GitHub:
    def __init__(
        self, token: str | None = None, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "vegapunk",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._authenticated = bool(token)
        # Redirects are not followed: a renamed repository is reported, not chased.
        self._client = httpx.Client(
            base_url=API,
            headers=headers,
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            response = self._client.get(path, params=params)
        except httpx.HTTPError:
            raise GitHubError("Couldn't reach GitHub.") from None
        status = response.status_code
        if status == 200:
            try:
                return response.json()
            except ValueError:
                raise GitHubError("GitHub's answer could not be read.") from None
        if status == 401:
            raise GitHubError("GitHub rejected the token.")
        if status in (403, 429) and response.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubError(self._limit_message(response.headers.get("x-ratelimit-reset")))
        if status in (403, 404):
            hint = "" if self._authenticated else " A private repository needs a GitHub token."
            raise GitHubError(f"GitHub has no such repository, or it can't be read.{hint}")
        if status in (301, 302, 307, 308):
            raise GitHubError("That repository has moved. Add it under its new name.")
        raise GitHubError(f"GitHub answered with an error ({status}).")

    def _limit_message(self, reset: str | None) -> str:
        when = ""
        if reset and reset.isdigit():
            at = datetime.fromtimestamp(int(reset), UTC)
            when = f" until {at.strftime('%I:%M %p').lstrip('0')} UTC"
        more = "" if self._authenticated else " A GitHub token raises the limit."
        return f"GitHub's request limit is used up{when}.{more}"

    def repo(self, owner: str, name: str) -> dict:
        """What a repository is: its exact name, description, default branch, whether it is
        private."""
        check_names(owner, name)
        data = self._get(f"/repos/{owner}/{name}")
        if not isinstance(data, dict):
            raise GitHubError("GitHub's answer could not be read.")
        return {
            "owner": str((data.get("owner") or {}).get("login") or owner),
            "name": str(data.get("name") or name),
            "description": data.get("description")
            if isinstance(data.get("description"), str)
            else None,
            "default_branch": str(data.get("default_branch") or "") or None,
            "private": bool(data.get("private")),
        }

    def latest_release(self, owner: str, name: str) -> dict | None:
        """The newest published release, or None when the repository has none."""
        check_names(owner, name)
        try:
            data = self._get(f"/repos/{owner}/{name}/releases/latest")
        except GitHubError as exc:
            # A repository with no release answers 404, like one that does not exist; the
            # caller has already read the repository itself, so this means "no release".
            if "no such repository" in str(exc):
                return None
            raise
        if not isinstance(data, dict) or not isinstance(data.get("tag_name"), str):
            return None
        return {
            "tag": data["tag_name"],
            "name": data.get("name") if isinstance(data.get("name"), str) else None,
            "published_at": data.get("published_at")
            if isinstance(data.get("published_at"), str)
            else None,
            "url": data.get("html_url") if isinstance(data.get("html_url"), str) else None,
        }
